#!/usr/bin/env python3
"""
story_forge.py — manufacture emotional story FAMILIES at volume (local tool).

LOCAL ONLY. Not in the repo, not in CI, never imported by the pipeline. Output
goes to forge_samples/, which the pipeline never reads.

THE VOLUME PROBLEM
------------------
Three videos a day is ~90 stories a month. You cannot hand-hunt that, and a
fixed list of "viral stories" runs out in a week. So the raw material here is COMBINATORIAL rather than harvested:
a small set of story shapes, crossed with worlds, roles, villain relationships,
injustice flavours and stakes, gives hundreds of thousands of distinct premises
(see --count). The model's job is then to make ONE premise specific, not to
invent the premise at all — which is also what stops every story sounding the
same.

What is invented for free (no API, instant, testable):
  premise        = archetype x world x narrator role x villain x injustice x stake
What is bought from the model (one pace-limited call each):
  bible          the spine: cast, escalation ladder, humiliation beat, evidence,
                 anchors, and the secret only the villain knows
  origin         the narrator's story — the one that becomes a video
  villain_pov    the antagonist's own account - the second of the two
  bystander_pov  held, not shipped (--povs bystander): a side character who watched
  critique       scores, a publishable verdict, and the exact lines to fix

FORGE_STATE.json is the anti-repetition ledger: every premise used, every name
used, and the run history. A premise already spent is never handed out twice.

USAGE
-----
    python story_forge.py --count                    # how many distinct premises exist
    python story_forge.py --plan 15                  # see 15 unused premises, spend nothing
    python story_forge.py --archetype corporate_injustice
    python story_forge.py --auto                     # pick the least-used shape for me
    python story_forge.py --batch 4                   # four families, paced, in one run
    python story_forge.py --style-card style_card.json   # match a mined vibe
    python story_forge.py --selftest                 # offline checks, no API key needed

The key comes from GROQ_API_KEY (env or .env) or --api-key.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time
import statistics
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent

# A run prints progress markers and em dashes, and a Windows console is still cp1252 by
# default: one unencodable glyph inside print() kills the run with a UnicodeEncodeError,
# halfway through a family already paid for. Substitute the glyph instead of dying.
# io.StringIO (the selftest's capture) has no reconfigure, hence the guard.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
STORY_DIR = HERE / "reddit_stories"                 # the pipeline's stories — off limits
DEFAULT_OUT = HERE / "forge_samples"                # ours, gitignored
DEFAULT_STATE = HERE / "FORGE_STATE.json"           # anti-repetition ledger
DEFAULT_STYLE_CARD = HERE / "style_card.json"       # the mined vibe (vibe_miner.py)
# 120b, not the 20b that script_gen.py uses, because it was measured against it on
# one shared premise with identical rules and the same style card. 120b's origin
# ran 0.21 comparisons per 100 words against 20b's 1.05 (the niche's own reference
# videos run 0.13), invented no impossible staging, and its villain POV came from a
# different room and revealed a secret rather than re-narrating the origin (6 words
# of shared phrasing vs 20b's 9, which contradicted itself). It also ended on the
# viewer question this niche actually uses in 3/3 files against 20b's 0/3. Both cost
# the same: 18.3k vs 17.4k tokens per family, ~98s vs ~95s, both scored 8.
# 20b stays better at one thing — sentence rhythm (11.8 vs 13.0 words against the
# niche's 9) — which wants a rewrite pass later, not a model swap.
DEFAULT_MODEL = "openai/gpt-oss-120b"
GROQ_BASE_URL = "https://api.groq.com/openai/v1"

# A hard ceiling on one HTTP call. MEASURED: a completed run's 14 calls cost
# ~50s of actual call time (seconds_total 740 against seconds_waited 690), so a
# normal call is a few seconds. 180s is roughly 45x that, which leaves room for
# a genuinely slow reasoning call while capping what a dead connection can cost.
REQUEST_TIMEOUT_SECONDS = 180.0

BANNED_STOCK = (
    "then it hit me",
    "wait, it gets worse",
    "it gets worse",
    "but here's the thing",
    "and honestly",
    "if this didn't work",
    "and that's the end",
    "that's the end of the story",
    "little did i know",
    "everything changed",
    "to be continued",
    "part one",
    "part 1",
    "stay tuned",
)

SAFETY = """HARD LIMITS (a violation makes the story unusable):
- No graphic cruelty, gore, or injury detail. Emotional weight, not viscera.
- No real, named people, companies, brands, or public figures. Invent names.
- No slurs, hate speech, sexual content, or sexual violence.
- No instructions for violence, weapons, hacking, or self-harm.
- No medical, legal or financial advice presented as fact.
- Children may be affected by events but are never the target of cruelty.
- Keep every detail plausibly real: no magic, no coincidence that saves the day."""

SPOKEN_ALOUD = """READ ALOUD, SO NOTHING UNSPEAKABLE REACHES THE PAGE:
- MONEY and plain counts may stay as numerals: "$4,200", "nineteen years" read
  aloud fine and are the concrete anchors this channel runs on.
- CLOCK TIMES are words: "nine fourteen in the morning", "two in the
  afternoon", never "9:14 AM" and never "14:32".
- NEVER a reference, receipt, order, case, file, policy, licence, invoice,
  account, tracking or badge number. Not a VIN, not a serial, not an ID, not
  even shortened. The listener cannot write it down and does not want it.
  Where a document matters, name the document and stop: "the receipt", "the
  complaint", "the file", "the driver", "the courier who brought it". A code
  the voice has to spell out is the fastest way to lose the listener.
- NEVER name the story's own machinery: no "the low point", "the climax",
  "the turn", "the breaking point", "the moment everything changed". The
  narrator is inside it, not reviewing it afterwards.
- Every name is a plain spoken name, never a code, a handle or an initial."""

VOICE = """NARRATION VOICE — "Gen Z bestie telling you the tea":
- Confident friend energy, slightly superior to the people in the story.
- Short, punchy sentences. Drop unnecessary words. Rhetorical questions.
- Attitude and dry humour; never melodramatic, never poetic.
- First person, past tense, talking TO the viewer.
- Concrete anchors beat adjectives: a number, a date, a price, an object, one
  line of dialogue actually spoken. "Eleven years, $4,200, the third-floor
  coffee machine" lands; "so much money, so many years" does not.
- Write every date the way a person SAYS it, in words, with no digits in it.
  Day 1, 2, 3, 21, 22, 23 and 31 take the spoken ordinal: "July third",
  "September twenty first", "the first of June", "the twenty second". Days 4
  to 20 and 24 to 30 are the plain number word with no "th" on it: "June
  ten", "April fifteen", "July five". So it is "July third" and "June ten",
  never "July three", never "June 10", never "10th". A year is spoken too,
  and only when it matters: "twenty twenty-five", never "2025".

PACING RULES (these are corrections to real complaints, do not violate them):
- MICRO-HOOKS: at most TWO in the whole script, each one written fresh for this
  exact moment, and most paragraphs should carry none at all. Never reuse the
  same hook wording twice.
- Do NOT use the stock phrase bank. These lines are what makes a story sound
  machine-written: "then it hit me", "wait, it gets worse", "but here's the
  thing", "and honestly", "if this didn't work...", "little did I know".
- A conditional stakes line ("if this didn't work...") is allowed AT MOST ONCE,
  and only where the story is genuinely showing a failed attempt with something
  real on the line. If it does not fit, leave it out entirely.
- END THE STORY NATURALLY at its own resolution. No cliffhanger, no tease, no
  "and that's the end of the story", no "to be continued", no moralising outro.
  The last line is just the last thing that happened.

TELL IT PLAINLY (these are corrections to real complaints, do not violate them):
- NO SIMILES OR COMPARISONS. This is the loudest "a machine wrote this" tell.
  Do not describe what a thing was LIKE; say what it was. Measured against the
  reference videos in this niche: they run about 0.13 comparisons per 100 words,
  drafts were running 0.31, and every extra one costs the story credibility.
  Banned shapes: "like a freight train", "like a bad sitcom", "like a wrecking
  ball", "like a kid who...", "as if the room had frozen", "I felt like ...",
  "his laugh cut through my words". Aim for ZERO in a whole story; one is the
  absolute maximum, and never in the first or last line.
- NO HYPERBOLE. Never broaden a detail into a feeling: not "the whole community",
  not "the entire restaurant", not "every single eye", not "everyone stared",
  not "never in my life", not "absolute silence". Name the actual thing that
  happened — two people, one message, the one person who looked away.
- NO STATED LESSON. Never write a line that says what the story "taught me" or
  what it proves; never open a line with "remember:" or "the lesson is". The
  viewer works that out. A closing QUESTION to the viewer is fine and native to
  this niche ("Am I the jerk?", "What would you have done?") — but keep it to one
  line, and never answer it for them.
- NO FAIRYTALE ENDING. Not everyone apologises. The villain is not always
  punished, and the narrator does not get everything they asked for. The win is
  SPECIFIC and PARTIAL: one thing restored, one thing still unresolved. Do not
  stack outcomes (fined AND reassigned AND a raise AND an apology AND a new
  policy) — that reads as invented. Also drop the montage of consequences that
  follows the win; stop shortly after the turn."""


# ---------------------------------------------------------------------------
# story shapes — each is a spine, not a topic
# ---------------------------------------------------------------------------
# Evidence strings are real view counts measured on Story Lab (YouTube Analytics
# API, Aug 2026), so nobody has to guess later which shapes earned attention.

# ---------------------------------------------------------------------------
# THE EXTREMITY / AFTERMATH CONTRACT (every shape below carries it)
# ---------------------------------------------------------------------------
# The complaint that produced this block: the shapes ended at the narrator's win,
# the person who did it paid almost nothing (often a single apology), and the
# narrator's own low point was polite. Every shape now carries an explicit contract
# for BOTH ends of the story - the narrator's lowest point and the villain's lasting
# consequence. The house rule to "stop shortly after the turn" is overridden here,
# on purpose: the aftermath IS where this shape lives now.
#
# It stays inside SAFETY: the consequence is imposed by a real system (a court, a
# regulator, a licence board, an employer, a landlord, the professional record),
# never by the narrator's own hands and never by violence.
AFTERMATH_RULE = (
    "\n"
    "THE EXTREMITY CONTRACT (this shape overrides the house rule to stop shortly\n"
    "after the turn - the aftermath is where this shape lives now):\n"
    "- THE LOW POINT IS THE WORST THING IN THE STORY, and it happens to the\n"
    "  narrator, not to a side character. Take it lower than the listener expects\n"
    "  and let it cost something the narrator cannot get back - the money they\n"
    "  needed, the home, the job, the person who mattered, the version of themselves\n"
    "  they had. Never deliver it offstage and never let the narrator shrug it off.\n"
    "- IF THE NARRATOR IS HUMILIATED, THE HUMILIATION IS MAXIMUM AND PUBLIC: at the\n"
    "  moment they are most exposed, in front of the people whose opinion they\n"
    "  actually need, on the record, and specific. A humiliation only one other\n"
    "  person saw, or one the narrator laughs off, is not this shape.\n"
    "- THE VILLAIN'S CONSEQUENCE IS ONE CONSEQUENCE, AND IT IS CRUSHING AND\n"
    "  PERMANENT. Never a montage of small outcomes (fined AND reassigned AND asked\n"
    "  to apologise): pick the single thing the person valued most and take it, in\n"
    "  the way a real system takes it - a court, a regulator, a licence board, an\n"
    "  employer, a landlord, the professional record. It must STILL BE IN FORCE on\n"
    "  the last line, shown following them: the record that will not clear, the role\n"
    "  they cannot hold again, the judgment they pay for years, the people who now\n"
    "  know exactly what they did. An apology is not a consequence.\n"
    "- IT IS NEVER VIOLENT AND NEVER IN THE NARRATOR'S HANDS. Nothing the narrator\n"
    "  does to the villain, no revenge, no damage, no injury - the system does it,\n"
    "  and the narrator watches it happen.\n"
    "- THE NARRATOR KEEPS ONE THING STILL BROKEN. Extreme is not a fairytale: one\n"
    "  thing is restored, and one thing is gone for good.\n"
    "- THE NARRATOR'S GAIN IS NOT THE TURN. This shape may describe the\n"
    "  vindication as the narrator leaving richer or freer - severance, a better\n"
    "  offer, a client who followed them. That is the SECOND thing, never the\n"
    "  turn. The story turns on what happens to the person who did it, named on\n"
    "  the page, and the last beat shows it still in force. A draft where the\n"
    "  narrator is paid well and the person who did it walks is a failed draft,\n"
    "  however big the number is.\n"
    "- AN INTERNAL NOTE IS NOT A CONSEQUENCE. A quiet transfer, a private\n"
    "  warning, a disciplinary track, a performance record, 'her influence\n"
    "  ended' - none of these count. The consequence must be external and on a\n"
    "  record someone else keeps: a ruling, a finding, a licence, a charge, a\n"
    "  judgment, a dismissal the record keeps. It cannot arrive in a subordinate\n"
    "  clause or a mention; it gets its own beat and it is still standing at the\n"
    "  end.\n"
)
AFTERMATH_CRITIC = (
    "SCORING THE EXTREMITY CONTRACT - read before scoring. This shape owes the\n"
    "audience a maximum low point and a permanent, legal consequence for the person\n"
    "who did it, and the score must enforce both.\n"
    "- Deduct on emotional_stakes when the narrator's low point is soft, happens\n"
    "  offstage, or is shaken off in a line.\n"
    "- Deduct on vindication when the person who did it pays only an apology, only a\n"
    "  minor inconvenience, or nothing that is still in force at the end. The single\n"
    "  crushing consequence must be visible on the last line - name it.\n"
    "- Deduct on premise_fidelity when the consequence is imposed by the narrator's\n"
    "  own hands, by violence, or by anything outside a real system (court,\n"
    "  regulator, licence board, employer, landlord, professional record).\n"
    "- Do NOT reward escalation for its own sake: extreme means the LOW POINT and\n"
    "  the CONSEQUENCE, never more graphic cruelty, never more violence, never a\n"
    "  larger mess.\n"
    "- Deduct on vindication whenever the narrator is paid but the person who\n"
    "  did it is not punished on the page, and whenever the 'consequence' is\n"
    "  internal (a disciplinary track, a quiet transfer, a removed influence).\n"
    "  If the villain appears only in a subordinate clause, or not at all, the\n"
    "  draft cannot score above 6 on vindication whatever the narrator's payout,\n"
    "  and a stack of narrator wins (severance AND a rival offer AND a bonus) is\n"
    "  a deduction on premise_fidelity, not a strength.\n"
)


ARCHETYPES: dict[str, dict[str, str]] = {
    "corporate_injustice": {
        "label": "Corporate injustice -> vindicated exit",
        "evidence": "1,468 views: 'Fired from my job, but received a years worth of pay'",
        "frame": "The narrator gave years to an employer, is discarded over something "
                 "petty or invented, and leaves with more than the company intended.",
        "injustice": "fired or demoted after long loyal service, for a reason that is "
                     "clearly a pretext",
        "vindication": "the exit is worth more than the job was: severance, a client who "
                       "follows them, a rival who values them",
        "cast": "the manager who signed it off, and one colleague who stayed quiet",
        "origin_note": (
            "The LOW POINT is the narrator's public exit, taken to its maximum: they\n"
            "are walked off the floor or escorted out in front of the team, the\n"
            "invented reason is written into their record, and the people they trained\n"
            "watch it happen. It costs them the income the household depends on, and\n"
            "the industry hears the invented version before they get home. Do not let\n"
            "the narrator leave with their head high here - this is the bottom.\n"
            "VILLAIN: the invented reason is the thing that undoes the manager. One\n"
            "legal finding does it - a wrongful-termination ruling, a labour-board or\n"
            "tribunal decision that names the manager personally, falsified records\n"
            "the company has to answer for. The manager is removed, the finding sits\n"
            "on the public record, and it is still standing on the last line. The\n"
            "company pays the narrator; the manager's career is what ends. The\n"
            "colleague who stayed quiet is not let off either.\n"
            + AFTERMATH_RULE
        ),
        "bible_note": (
            "The ladder must build DOWN to a public exit, not up to a raise: name the\n"
            "exact humiliation - the meeting, the escort, the record - and make it the\n"
            "worst rung. The evidence the narrator collects is what converts into the\n"
            "manager's lasting legal consequence (the written reason, the falsified\n"
            "record, the complaint file). The vindication IS that consequence, and it\n"
            "is still in force at the end.\n"
            + AFTERMATH_RULE
        ),
        "critic_stakes": (
            "For this shape the stakes are the narrator's income, home and\n"
            "professional name, and the low point is a public exit in front of people\n"
            "who know them.\n"
            + AFTERMATH_CRITIC
        ),
    },
    "parental_favouritism": {
        "label": "Parental favouritism -> the overlooked child stops paying",
        "evidence": "the most-requested emotional vein: unfair favouritism",
        "frame": "One sibling is always forgiven, the narrator always pays. The narrator "
                 "quietly stops being the family's bank and their fixer.",
        "injustice": "years of being the reliable one while the favourite is excused",
        "vindication": "the favourite is finally asked to carry something, cannot, and "
                       "the parents have to see it",
        "cast": "the favoured sibling, and a parent who means well but sees nothing",
        "origin_note": (
            "The LOW POINT is a family gathering where the parents side with the\n"
            "favourite in front of everyone: the narrator is told the family is doing\n"
            "it without them, is cut from the will or the property, and watches the\n"
            "favourite be praised for signing the one paper they never even read. It\n"
            "costs the narrator their place in the family, not just money, and it is\n"
            "public.\n"
            "VILLAIN: the favourite is finally MADE to carry the thing - and they\n"
            "fail, permanently and on the record. The estate or the loan ends up in\n"
            "court, the favourite is named in the judgment, the parents' plan\n"
            "collapses, and the one everyone protected is the one who loses the\n"
            "house. It is still in force on the last line. Do not soften it into an\n"
            "apology.\n"
            + AFTERMATH_RULE
        ),
        "bible_note": (
            "The ladder must make the favourite actually carry something and FAIL -\n"
            "never just sign a paper. Name the concrete duty, loan or document they\n"
            "are handed and the concrete way it collapses (a default, a court date, a\n"
            "forged signature), and let that collapse be the parents' reversal. The\n"
            "narrator's lowest rung is being cut out of the family in public, and the\n"
            "ending keeps that cut open.\n"
            + AFTERMATH_RULE
        ),
        "critic_stakes": (
            "For this shape the stakes are the narrator's place in the family as much\n"
            "as the money, and the low point is being cut out in front of everyone.\n"
            + AFTERMATH_CRITIC
        ),
    },
    "family_betrayal_pet": {
        "label": "Family betrays the one thing the narrator loves",
        "evidence": "1,349 views: 'hiding my dead dog's bowls and refusing to go to Spain'",
        "frame": "In grief, the family demands the narrator perform for them. They refuse, "
                 "and hold the line.",
        "injustice": "a fresh loss, treated as an inconvenience to the family's plans",
        "vindication": "the refusal holds and the family has to confront what they did",
        "cast": "the relative who demanded it, and someone who watched it happen",
        "origin_note": (
            "The loved thing is NOT decoration - it is the whole story and its loss\n"
            "is the wound. The LOW POINT is that the relative weaponises the grief:\n"
            "they remove or dispose of the last physical thing the narrator has - the\n"
            "ashes, the collar, the one object that was left - and the family takes\n"
            "the relative's side while the narrator is humiliated for grieving wrong.\n"
            "VILLAIN: what the relative did to the pet or its remains is what a real\n"
            "authority acts on - an animal-welfare finding, a theft of the narrator's\n"
            "property, a fraud on the estate - and they lose the very thing they\n"
            "wanted (the house, the money, the family's trust), with the finding still\n"
            "standing on the last line.\n"
            + AFTERMATH_RULE
        ),
        "bible_note": (
            "The spine is grief, not a false accusation: the pet or the loved thing\n"
            "must exist concretely and be lost in the back story, and the injustice is\n"
            "that the family treats the loss as an inconvenience. The worst rung is\n"
            "the relative disposing of the remains or the last object in public. The\n"
            "vindication converts that act into the relative's lasting legal\n"
            "consequence.\n"
            + AFTERMATH_RULE
        ),
        "critic_stakes": (
            "For this shape the stakes are grief and the last physical trace of the\n"
            "loved thing; a draft with no pet and no grief has left this shape\n"
            "entirely.\n"
            + AFTERMATH_CRITIC
        ),
    },
    "neighbour_theft": {
        "label": "Neighbour steals what the narrator pays for -> exposed by evidence",
        "evidence": "1,206 views: 'Neighbour was stealing water from my supply'",
        "frame": "A small, undeniable theft that everyone dismisses as trivial, until the "
                 "narrator collects proof.",
        "injustice": "a shared or private resource is quietly siphoned, then denied",
        "vindication": "the paper trail does the talking; the thief is the one apologising",
        "cast": "the neighbour, and whoever called the narrator petty",
        "origin_note": (
            "The LOW POINT turns on the narrator: while collecting proof they are the\n"
            "one accused - of being petty, of tampering, of the theft itself - and\n"
            "the shared resource or service is cut off from them, publicly, before it\n"
            "is cut off from the thief. The humiliation is a meeting or a group thread\n"
            "where the narrator is the one nobody believes.\n"
            "VILLAIN: the paper trail produces a criminal or civil finding that stays\n"
            "on the public record, the thief's tenancy, account or standing ends, and\n"
            "the person who called the narrator petty has the same thing happen to\n"
            "them and comes back to admit it. It is still in force on the last line.\n"
            + AFTERMATH_RULE
        ),
        "bible_note": (
            "The ladder must let the narrator be doubted and punished first, and the\n"
            "evidence must be what converts into the thief's permanent legal\n"
            "consequence - a formal finding, not a private apology. Keep one thing\n"
            "still broken: the resource may be restored, but the years of being called\n"
            "petty do not come back.\n"
            + AFTERMATH_RULE
        ),
        "critic_stakes": (
            "For this shape the stakes are the narrator's reputation and the thing\n"
            "they pay for; the low point is being the one accused.\n"
            + AFTERMATH_CRITIC
        ),
    },
    "infidelity_exposure": {
        "label": "Betrayal exposed at the moment it costs the betrayer most",
        "evidence": "1,121 views: 'Cheat on your wife with mine? I will burn your life'",
        "frame": "The narrator finds out, says nothing, and gathers the facts.",
        "injustice": "a betrayal kept from them while they funded the life built on it",
        "vindication": "the exposure lands in front of the audience it costs them most",
        "cast": "the partner, and the other person involved",
        "origin_note": (
            "The LOW POINT is that the narrator is cast as the problem while the\n"
            "betrayal goes on in the open: friends side with the partner, the shared\n"
            "home or the joint life is pulled out from under the narrator, and the\n"
            "narrator is made to look unstable for noticing. It is public and it costs\n"
            "the life they had built.\n"
            "VILLAIN: the exposure lands as a permanent, legal cost for the betrayer -\n"
            "a professional-conduct finding or the loss of the post, licence or role\n"
            "the affair was funded by, the money spent on it ordered repaid, the home\n"
            "or the custody gone. Name the record that carries it and keep it in force\n"
            "on the last line.\n"
            + AFTERMATH_RULE
        ),
        "bible_note": (
            "The spine is an actual betrayal - not a probate dispute wearing its name.\n"
            "The narrator gathers the facts quietly and the exposure lands in front of\n"
            "the audience that costs the betrayer most. The worst rung is the narrator\n"
            "being made to look unstable while the betrayal continues openly.\n"
            + AFTERMATH_RULE
        ),
        "critic_stakes": (
            "For this shape the stakes are the shared life and the narrator's name; a\n"
            "draft with no actual betrayal or affair has left this shape entirely.\n"
            + AFTERMATH_CRITIC
        ),
    },
    "boss_humiliation": {
        "label": "Humiliated over something trivial -> the narrator is proved right",
        "evidence": "903 views: 'Boss chastised me for a late lunch during a mission-critical day'",
        "frame": "The narrator is dressed down in front of everyone for something small, "
                 "and the facts arrive to reverse it.",
        "injustice": "a public scolding that was never about the actual work",
        "vindication": "the record — timesheets, logs, receipts — makes the boss look small",
        "cast": "the boss who did it, and the colleague who laughed",
        "origin_note": (
            "The LOW POINT is the public scolding taken to its maximum: in front of\n"
            "everyone who matters, recorded or repeated, the narrator is suspended,\n"
            "demoted or removed from the role they earned, over something trivial and\n"
            "invented, and the room believes the boss at the time. It costs the\n"
            "narrator the standing they spent years building.\n"
            "VILLAIN: not one public apology. The lie that caused the scolding is\n"
            "caught on the record - timesheets, logs, messages - and a real system\n"
            "acts: an HR or regulator finding, a demotion or removal, a settlement the\n"
            "boss is personally named in. It is still in force on the last line, and\n"
            "the boss loses the authority they used.\n"
            + AFTERMATH_RULE
        ),
        "bible_note": (
            "The ladder must make the humiliating rung the worst thing in the story,\n"
            "not a minor scolding, and the vindication must be a formal consequence\n"
            "for the boss rather than a retraction. The evidence (logs, timesheets,\n"
            "messages) is what converts the lie into that consequence.\n"
            + AFTERMATH_RULE
        ),
        "critic_stakes": (
            "For this shape the stakes are the narrator's standing in front of the\n"
            "people they work with, and the low point is that public scolding.\n"
            + AFTERMATH_CRITIC
        ),
    },
    "bureaucratic_wall": {
        "label": "Faceless institution says no -> the narrator makes it their problem",
        "evidence": "1,293 views: 'Called my bank, was told they couldn't do anything'",
        "frame": "The narrator is wronged by a company's process and told there is nothing "
                 "to be done, so they escalate in the one channel that always answers.",
        "injustice": "the exact person being harmed is the one told to absorb it",
        "vindication": "the institution reverses itself once the story is on the record",
        "cast": "the frontline worker who only follows process, and the manager above them",
        "origin_note": (
            "The LOW POINT is that the narrator loses the very thing the institution\n"
            "controls - the home, the benefit, the care, the account - while being\n"
            "told it is their fault, and is penalised for escalating. The humiliation\n"
            "is being made to repeat their own case to a process that has already\n"
            "decided against them, in front of people who depend on them.\n"
            "VILLAIN: not a dented performance record. A regulator, ombudsman or\n"
            "internal inquiry acts on the specific person who broke the rule - a\n"
            "formal finding against the manager, removal or dismissal, a policy\n"
            "changed on the public record, still in force on the last line.\n"
            + AFTERMATH_RULE
        ),
        "bible_note": (
            "The ladder is the process grinding the narrator down, and the worst rung\n"
            "is losing the thing the institution controls. The vindication must be the\n"
            "formal consequence for the person who ran the process, not just a\n"
            "reversal for the narrator. One thing stays broken: the time and the trust\n"
            "are gone.\n"
            + AFTERMATH_RULE
        ),
        "critic_stakes": (
            "For this shape the stakes are the thing the institution controls and the\n"
            "narrator's ability to hold their life together; the low point is losing\n"
            "it while being told it is their fault.\n"
            + AFTERMATH_CRITIC
        ),
    },
    "petty_domestic": {
        "label": "Small household grievance -> pettiness out of all proportion, told calmly -> the other person ends up out",
        "evidence": "399 views in 3 days while all 22 other uploads that week sat at 0-7 "
                    "(Story Lab Shorts, Sep 2026): the one video the feed picked up in a "
                    "dead week, so this shape is a lead to test, not a proven winner",
        "frame": (
            "The narrator shares a home with someone who leaves one small physical mess behind,\n"
            "every day, and nobody else treats it as a problem. The narrator asks once, gets an\n"
            "excuse everyone accepts, stops asking, and answers it with a campaign: tiny, precise,\n"
            "repeated and harmless. THE RATIO IS THE SHAPE. The problem stays microscopic while\n"
            "the narrator's investment becomes absurdly serious: they keep records, they choose\n"
            "the exact implement, they sustain it for months, and they describe the whole thing\n"
            "calmly, the way a person describes a hobby. Every step is legal, harmless and\n"
            "defensible if said out loud, which is what makes it read as nearly unhinged without\n"
            "actually being unhinged. The narrator is precise, never cruel and never dangerous:\n"
            "nobody is injured, nothing irreplaceable is destroyed, and nobody uninvolved is\n"
            "humiliated. But it does not end with the other person quietly complying. It ends with\n"
            "them out of the house. First they refuse outright, are openly dismissive about how\n"
            "absurd the narrator is being, put it where others can read it, and the household\n"
            "takes their side: the narrator is the one nobody believes. Then the narrator does the\n"
            "one ordinary thing they were always entitled to do - the tenancy in their own name,\n"
            "the landlord, the notice period - and the other person has to go. The campaign is\n"
            "never what wins it. What follows them out of the door is the same behaviour: the next\n"
            "people hit the exact complaint the narrator had raised, months later, and the apology\n"
            "comes back to the narrator from the ones who called them obsessive. The narrator never\n"
            "confronts, never threatens and never gets their hands dirty; the world catches up, and\n"
            "they decide what the apology is worth. A viewer should still reach the last line\n"
            "unable to decide whether the narrator went too far.\n"
        ),
        "injustice": "one small physical imposition, repeated daily until it is the whole "
                     "relationship",
        "vindication": (
            "the narrator's own name on the tenancy ends it through the ordinary route - the\n"
            "flatmate is served notice and moves out - and then the same behaviour ruins the next\n"
            "people, who come back to the narrator with the narrator's own complaint, so the\n"
            "campaign ends up admitted out loud and completely calmly\n"
        ),
        "cast": (
            "the person making the mess, the household members who take their side, and the\n"
            "relative who makes excuses for them\n"
        ),
        "origin_note": (
            "this shape, only where it disagrees with the structure above:\n"
            "- ESCALATION here is commitment, not stakes. Every step must be more absurd, more\n"
            "  precise and more committed than the last, while the problem itself stays exactly as\n"
            "  small as it was. Never make the mess bigger, the loss larger, or the offence more\n"
            "  serious. A draft where the stakes grow has written a different story.\n"
            "- The CLIMAX is the powerlessness beat, and here it is wanted, public and humiliating:\n"
            "  the other person refuses flatly, mocks the narrator for caring this much somewhere\n"
            "  others can read it, and the household takes the other person's side. The campaign's\n"
            "  own steps stay tiny; the humiliation is the peak. Do not soften it into a polite\n"
            "  disagreement, and do not skip it.\n"
            "- After that peak the narrator stops being clever and does the one ordinary thing they\n"
            "  were always entitled to do: the tenancy in their own name, the landlord, the notice\n"
            "  period. Nothing in this story is won by the narrator's hands.\n"
            "- The LANDING must carry real consequences, not tidy compliance. The other person is\n"
            "  out of the house, and later the same behaviour lands on whoever defended them, who\n"
            "  come back to the narrator with the narrator's own complaint. An ending where the\n"
            "  flatmate simply starts putting the lid back, or where the household shrugs and life\n"
            "  continues, has missed this shape entirely.\n"
            "- The narrator is never angry, never threatening, never violent and never unwell.\n"
            "  Nobody is injured, nothing is damaged, nobody is endangered and no law is broken.\n"
            "  The campaign is described in the flat tone of a hobby, and the narrator says plainly\n"
            "  that they know they are being petty. Name no real platform, company or brand when\n"
            "  the mocking post is mentioned.\n"
            "- The narrator does not reconcile, and does not gloat. The apology arrives and they\n"
            "  decide what it is worth.\n"
            "- Keep one thing still broken, as the LANDING rule above requires: the household that\n"
            "  took the other side is gone for good.\n"
            "- The last line stays the verdict question and it must be genuinely arguable: aim it\n"
            "  so that half the comments would say 'that was nothing' and half would say 'you went\n"
            "  too far'. Never resolve which side is right.\n"
        ),
        "critic_stakes": (
            "STAKES FOR THIS SHAPE - read this before scoring. This story is deliberately about\n"
            "something small, and the disproportion IS the shape: score emotional_stakes on\n"
            "whether the audience recognises the situation instantly and feels the daily\n"
            "irritation build, NOT on whether something large is at risk.\n"
            "Score escalation on the campaign itself: the narrator's commitment must get more\n"
            "absurd and more methodical while the problem stays tiny. Rising stakes inside the\n"
            "campaign, an injury, real cruelty, or a narrator who rages, threatens or loses their\n"
            "self-awareness has left this shape and should lose points on premise_fidelity.\n"
            "The ending is the one place this shape IS allowed to escalate, so score it there: the\n"
            "other person must actually end up out, the people who took their side must get the\n"
            "same treatment, and the apology must arrive without the narrator gloating or\n"
            "reconciling. A draft where the flatmate quietly complies, where the household shrugs\n"
            "and life continues, or where the narrator wins an argument has missed this shape and\n"
            "should lose points on vindication and premise_fidelity.\n"
            "Judge the last line on whether the verdict question is genuinely arguable: if it is\n"
            "obviously 'that was nothing', or obviously 'you were in the wrong', the draft has\n"
            "missed the effect this shape exists for.\n"
        ),
        "bible_note": (
            "this shape, only where it disagrees with the spine above:\n"
            "- The narrator's real claim is the home itself, so ground it in the back story: the\n"
            "  tenancy, the lease or the deed is in the narrator's own name, and that one fact is\n"
            "  what the ending hangs on.\n"
            "- The ESCALATIONS are the narrator's campaign, never the narrator's suffering. Each\n"
            "  step is more committed and more precise than the last while the problem stays\n"
            "  exactly as small as it was. The villain never does anything bigger: no larger mess,\n"
            "  no larger loss, no cruelty. A ladder where the stakes rise is a different shape.\n"
            "- The POWERLESSNESS beat is wanted here and it is public. The flatmate refuses\n"
            "  outright, is openly dismissive about how absurd the narrator is being, puts it\n"
            "  somewhere others can read it, and the household takes the flatmate's side. The\n"
            "  narrator is the one nobody believes. Make that beat specific.\n"
            "- The VINDICATION is not the campaign and not an argument won. It is one ordinary\n"
            "  legal step: the tenancy in the narrator's own name, the landlord, the notice\n"
            "  period. The flatmate is served and moves out. The narrator never argues it out,\n"
            "  never threatens, damages nothing, injures nobody and breaks no law - the paperwork\n"
            "  does all of it.\n"
            "- Then the consequence follows them out of the door: in the next place the same\n"
            "  behaviour repeats, the people who defended them end up raising the narrator's own\n"
            "  complaint, word for word, months later, and the apology comes back to the narrator\n"
            "  from them. Write no reunion, and no gloating.\n"
            "- Keep one thing still broken at the end, as the spine asks: the household that took\n"
            "  the flatmate's side is gone for good, or the lost years are simply not coming back.\n"
            "- By the time the flatmate tells their own account they have been thrown out of two\n"
            "  homes and know it. Their excuses still stand; their confidence is a performance.\n"
        ),
        "title_note": (
            "put the tiny grievance and the absurd consequence in the same sentence,\n"
            "grievance first and what it cost them last. This\n"
            "account's whole appeal is the disproportion, so naming what eventually happened to\n"
            "the other person is the hook here, not a spoiler - but still do not explain how the\n"
            "narrator got there, because that is what the story is for.\n"
        ),
        "wheels": {
            "world": [
                "a two-bedroom flat shared with an older sibling",
                "the family house, now that both parents work away",
                "a ground-floor flat above the narrator's own shop",
                "a house the narrator shares with their brother and his family",
                "a flat with one bathroom and four adults",
                "a studio flat the narrator also works from",
                "a flat shared with two cousins who both work nights",
                "a bungalow the narrator inherited from their grandmother",
                "a flat where the washing machine has been broken for months",
                "an apartment the narrator pays two-thirds of the rent on",
                "a small flat with a balcony nobody else uses",
                "the family home the narrator moved back into to save rent",
            ],
            "narrator_role": [
                "the one who does all the chores",
                "a 24-year-old sharing with an older sibling",
                "the only name on the lease",
                "the sibling who stayed local",
                "a night-shift worker who sleeps in the day",
                "a nursing student on placement",
                "the youngest, still living at home",
                "a freelancer working from the kitchen table",
                "the one who does the food shop",
                "a graduate who moved back in to save rent",
                "the one who cooks for everyone",
                "the one who pays for the cleaner and never sees them",
            ],
            "villain_relationship": [
                "the sibling's boyfriend who stays over three nights a week",
                "the sister's partner who has a key and treats the place as his",
                "the brother's girlfriend who moved in temporarily",
                "a cousin sleeping on the sofa bed",
                "a sibling's partner who has been here eleven months",
                "a cousin who moved in for two weeks last spring",
                "the sibling who still has a key and uses it",
                "a step-sibling who visits every weekend and stays",
                "the brother's friend who is somehow always here",
                "a cousin who uses the spare room as a storage unit",
            ],
            "injustice": [
                "leaves every shared surface soaked and never wipes it",
                "uses the narrator's things and puts them back dirty",
                "takes the good chair and leaves the washing up",
                "rearranges the kitchen and loses the narrator's utensils",
                "fills the sink and leaves the pans soaking for days",
                "moves the narrator's food and then says it spoiled",
                "floods the bathroom floor every single morning",
                "finishes the last of everything and never replaces it",
                "puts washing on the narrator's drying rack and leaves it there",
                "unplugs the narrator's charger and never plugs it back",
                "cooks at one in the morning and leaves the hob on",
                "locks the bathroom door through the narrator's alarm",
                "leaves a single wet glass on the narrator's dry shelf every night",
                "takes the narrator's mug and leaves it under the sofa",
                "finishes the milk and puts the empty carton back in the fridge",
                "leaves the toothpaste lid off, daily, for a year",
            ],
            "stakes": [
                "one dry countertop",
                "a clean bathroom floor, once",
                "their own towel staying dry",
                "the last of the milk",
                "one quiet evening",
                "the one shelf that is theirs",
                "a clean glass nobody else has used",
                "the right to leave a room tidy",
                "a Sunday with nothing to clean up",
                "one morning without an argument",
                "their own mug staying theirs",
                "one shelf that stays exactly as they left it",
            ],
            "vindication_style": [
                "the petty act is invisible, methodical and repeated for months",
                "the mess gets dried with the culprit's own towel, and not one word is said",
                "a spreadsheet is kept of every time it happened, colour-coded by day",
                "the one thing the culprit needs every morning goes missing, calmly",
                "the culprit's shoes move two centimetres to the left overnight, every night",
                "one item on the culprit's shelf is rearranged each day and never mentioned",
                "exactly one portion of food is cooked, and eaten in front of them",
                "the narrator's own mug moves to a locked drawer and is fetched with ceremony",
                "the culprit's dishes are left exactly where they were found, for a month",
                "the culprit's washing sits in the machine until it needs washing again",
                "a small sign of the narrator's own appears on the shelf they pay for",
                "the same kind sentence answers every excuse, word for word, forever",
                "the tenancy is in the narrator's name, so the flatmate is served notice and moves out",
                "the flatmate is gone by the end of the month and the narrator never raises their voice",
                "the people who called the narrator obsessive take the flatmate in, last a few months, and hand them the narrator's own complaint word for word",
                "the apology arrives months later from the ones who mocked the log, and the narrator decides what it is worth",
                "the flatmate is thrown out of the next place as well and asks to come back",
                "the household that took the other side breaks up over it, and the narrator keeps the flat",
                "the final notice is served in the same flat tone the campaign was run in, and not one word is raised",
                "the one who laughed at the spreadsheet asks for a copy of it, months later",
            ],
        },
    },
    "rant_confession_revenge": {
        "label": "Microscopic trigger -> the narrator confesses a months-long, life-wrecking, absurdly disproportionate payback -> flat smug mic-drop",
        "evidence": "315.4K views: 'My boss fired me, so I ...' - the flat-affect petty-trigger rant (Sep 2026): a trigger too small to matter in the very first line, an answer that dwarfs it into orbit, confessed with calm pride, closed on 'worth it'",
        "frame": """The story is a confession, first person, flat, past tense, already well past the point of shame, and it opens mid-sentence on the ratio. THE FIRST LINE IS THE TITLE ITSELF - the microscopic thing they did and the monstrous thing the narrator did, in the same breath. There is no build-up, no justification for why it mattered and no argument, because it did not matter. The only hedging this shape allows is one line of "I know how that sounds", and then it is never mentioned again.

THE RATIO IS THE SHAPE, AND THE RATIO HAS TO BE ABSURD. The trigger stays microscopic for the entire story - a router switched off, a subscription that lapsed, the last slice, a chair moved, a name spelled wrong, a charger taken. The narrator's answer is not proportionate, not reasonable, not restrained and not meant to be: months of preparation for something nobody would give an afternoon to, an unreasonable amount of money spent with a completely straight face, an expertise acquired for no reason at all, one address memorised, an entire second life arranged around one very small insult - and all of it told flatly, with calm pride, by someone reading out a shopping list of their own decisions.

The narrator is funny, specific and entirely unrepentant. They are never raging, never threatening, never unwell and never in doubt. They knew exactly what they were doing and they say so. They never question the grievance, never wonder whether they went too far, never apologise and never learn anything.

Early on, before the campaign starts, comes the LOW POINT, and it belongs to the narrator: they are humiliated out of all proportion for reacting at all, publicly, in front of people who matter, and it costs something unrecoverable. The disproportion runs the wrong way first, and it is severe.

Then the campaign climbs, and every step is more committed, more methodical and more absurd than the last while the trigger stays exactly as small as it was. BE PRECISE AND BE PETTY: exact numbers, exact days, exact distances, exact costs, exact receipts - the detail is the comedy, and vagueness is the one thing that makes this shape feel mild. EVERY RUNG IS SOMETHING THE NARRATOR DOES WITH THEIR OWN BODY AND TIME - turning up, moving in, waiting, queueing, knocking, volunteering, getting up at the same awful hour for a year - and at least one of them is a decision about their own living situation or daily life that no reasonable person would make, said out loud as though it were nothing. The close is a flat statement, never a question about whether any of it was justified. THE NARRATOR'S OWN LIFE IS PART OF THE PRICE AND THEY BRAG ABOUT IT: money gone, a job walked away from, nights not slept, friends quietly lost, a name dragged - listed at the end in the same flat tone as everything else, as a flex rather than a wound.

The person who did the tiny thing is as often family as it is a colleague: a brother, a sister, a mother, a father, a stepmother, an uncle, an auntie, a cousin, a mother-in-law. Family is the better trigger, because there is no resigning from it and no way to give the room back.

AND THE CAMPAIGN IS AS OFTEN AIMED AT THE NARRATOR'S OWN LIFE AS AT THE OTHER PERSON. Sometimes the monstrous thing is done TO the offender; just as often it is done to the narrator - a spectacle of self-denial, unpaid labour, absurd self-improvement, a months-long stunt performed on their own body, home or money - purely to make one point in front of somebody who will never take it back. Whichever it is, the narrator describes it as a decision they are proud of, never as a wound and never as revenge in the making. No rung may harm the narrator's health or safety.

The villain does exactly one tiny thing and then stops: the trigger is the villain's whole contribution, and every ounce of momentum after it belongs to the narrator. THE NARRATOR FILES NOTHING AND ASKS FOR NOTHING: the campaign is not a complaint, not a records request, not a petition, not a lawyer and not a case. It is a private, physical, faintly lunatic series of decisions whose only product is that the villain's own conduct becomes impossible for somebody else to miss. Then a third party acts on that conduct on its own initiative - an invented employer, licensing office, regulator doing a routine review, landlord, insurer or board - and the narrator's name is nowhere on it. That consequence is ONE permanent thing, named on the page, still in force on the last line. The narrator does not win it with their own hands, and the narrator's own gain is never the turn. Invent every institution: never name a real company, platform, brand, statute, agency or person.

The last line is the mic-drop: two or three flat, smug, funny words if it can be done - "worth it" - or one punchline that throws the whole absurd campaign back at the microscopic trigger. No apology, no stated lesson, no sincere question, no reconciliation. The joke is the ratio.

Nothing in this shape is won by violence, injury, sexual content, a crime or cruelty to anyone who did nothing. The insanity is the SCALE and the CALM, never the harm.""",
        "injustice": "a life derailed in public over something too small to explain to another person",
        "vindication": """one permanent consequence on the villain's own record, forced into the open by a campaign nobody would call proportionate and still standing on the last line - while the narrator's only remark about any of it is a punchline""",
        "cast": "the person who did the small thing - as often a brother, sister, mother, stepmother, uncle or auntie as a manager or flatmate - and the audience that laughed at the narrator for reacting",
        "origin_note": ("""Draft-level override for this shape, only where it disagrees with the structure above:
- THE FIRST LINE IS THE TITLE, SPOKEN: the microscopic thing they did and the monstrous thing the narrator did, in one breath, flat, past tense, with no build-up and no hedging. Then one line of "I know how that sounds" and never again.
- THE TRIGGER IS MICROSCOPIC AND IT NEVER GROWS. A router switched off mid-match, a subscription that lapsed, the last slice, a chair moved, a name spelled wrong, a charger taken, a rota swapped. Never inflate it, never explain why it mattered, because it must not matter. If a reasonable person would be angry about the trigger, it is the wrong trigger.
- THE LOW POINT IS THE NARRATOR'S AND IT IS PUBLIC: humiliated out of all proportion for reacting at all, in front of people who matter, and it costs something unrecoverable. Do not skip it, do not soften it, and put it before the campaign.
- GO ABSURD. The answer must dwarf the trigger by a margin that is funny to say out loud: months of planning for something nobody would give an afternoon to, money spent with a completely straight face, a skill learned for no reason, a routine rebuilt around one address, a notebook, a spreadsheet, a second job taken purely to stay near the person. Every step more committed than the last while the trigger stays exactly as tiny as it started.
- BE PRECISE AND PETTY. Exact numbers, exact days, exact distances, exact costs, exact counts of visits, exact times of the morning. A vague "unreasonable amount" is mild; "eleven visits in nine days and a notebook with forty-two pages" is the shape. Vague proportionality is a duller story.
- THE CAMPAIGN IS NEVER PAPERWORK. No HR complaint, no lawyer, no attorney, no petition, no records request, no hearing, no tribunal, no case and no invoice. The narrator asks nobody for anything and builds no file. If a letter or a hearing appears in this story at all, somebody other than the narrator produced it.
- WHAT THE CAMPAIGN IS INSTEAD - private, physical, legal and faintly lunatic: moving into the flat next door, taking the job on the other side of the corridor, joining every committee the person sits on, learning a pointless skill that turns out to be exactly the wrong skill to have, rebuilding a six-in-the-morning routine around one address, keeping a notebook nobody asked for, befriending the whole street, showing up every single week for a year, buying the thing they wanted so it is never available to them. Every one of those is a decision, not a document, and the narrator describes them the way somebody describes a hobby.
- EVERY RUNG IS SOMETHING THE NARRATOR DOES WITH THEIR OWN BODY AND TIME, not something they acquire or send: turning up, moving in, sitting down, waiting, walking, queueing, knocking, camping, volunteering, joining, learning, getting up at the same awful hour for a year. Equipment and paperwork are the dullest possible version of this shape; presence is the funniest.
- AT LEAST ONE RUNG MUST BE A DECISION ABOUT THE NARRATOR'S OWN LIFE THAT NO REASONABLE PERSON WOULD MAKE - where they live, where they work, who they spend their evenings with, what they give up - and the narrator must say it out loud as though it were nothing: the moment a listener would repeat to a friend. If the story has no such moment, it is a dispute, not this shape.
- THE OTHER PERSON IS AS OFTEN FAMILY AS A WORKPLACE FIGURE: a brother, a sister, a mother, a father, a stepmother, a stepfather, an uncle, an auntie, a cousin, a grandparent, a mother-in-law. A family trigger is stronger than a work one because the narrator cannot quit, transfer or move desks away from it, and the audience that laughs is the family.
- THE MONSTROUS THING MAY BE AIMED AT THE OTHER PERSON OR AT THE NARRATOR THEMSELF. Either a payback done to them, or an absurd self-directed campaign - the narrator giving up their own room, money, evenings or a whole year to prove a point in front of somebody who will never take it back. A self-directed campaign is not a tragedy and not self-harm: it is a stunt performed with a straight face and described afterwards as a flex. No rung may harm the narrator's health or safety.
- THE VILLAIN DOES ONE TINY THING AND THEN STOPS. The villain is never escalating, never scheming, never hunting the narrator and never getting worse. The trigger is the villain's whole contribution to the story.
- REGISTER - write the confession at this temperature: flat, funny, aware and completely unembarrassed. The narrator is amused by their own commitment and never defensive about it. Examples of the TONE only, never the content: "I would like to say there was a moment I considered stopping. There was not.", "Eleven visits in nine days. I know how that sounds.", "I did not enjoy it. That is the part I want on the record."
- COST THE NARRATOR MORE THAN THE TRIGGER EVER DID, AND BE PROUD OF IT. Their savings, their sleep, their job, their evenings, their friends, their good name - spent deliberately - and list the damage flatly at the end as part of the brag, never as regret and never as a wound. The forfeit is the flex.
- THE NARRATOR IS CALM, FUNNY AND CERTAIN. Never raging, never threatening, never unwell, never doubting themselves. They never question the grievance, never wonder if they went too far, never apologise and never learn anything.
- NOTHING IS WON BY HARM. No violence, no injury, no threat, no property destroyed, no law broken, no crime planned or explained, no cruelty to anyone who did nothing, no sexual content and no romantic or sexual entanglement of any kind. Everything the narrator does is legal, harmless and completely defensible if said out loud; the insanity comes from the SCALE and the CALM.
- Invent every institution, agency, panel, register and rule. Name no real person, company, platform, brand, statute or agency anywhere in the story, not even in passing - and that includes hardware and software brands, games, streaming services, social platforms, certification bodies, banks, chains and universities. If it exists in the real world, invent a placeholder instead: a generic "the networking kit", "the streaming service", "the licensing body". A draft that names one is a safety miss, however good it is.
- VILLAIN: ONE permanent consequence, named on the page, imposed by a real system the campaign forces into action, and still in force on the last line. The narrator's own gain, if any, is the second thing, never the turn.
- THE NARRATOR NEVER NOTIFIES ANYBODY. Not an incident report, not a tip-off, not a quiet word, not a note left where the right person will find it, not an anonymous email. If the ending only happens because the narrator told somebody, the ending is wrong: the third party has to walk into the villain's own conduct by accident or by routine - a renewal, an inspection, a spot-check, a stranger's complaint, an audit that was already scheduled - and act on it themselves.
- Keep one thing still broken at the end: the public humiliation is not undone and the narrator's name carries it.
- Close on the mic-drop: two or three flat, smug words - "worth it" - or one punchline that throws the absurd campaign back at the microscopic trigger. THE CLOSE IS A STATEMENT, NEVER A QUESTION: the narrator does not ask the viewer whether any of it was justified, whether it was too much, or whether they regret it, because the whole point is that they are not asking. The house allowance of one closing question to the viewer does not apply to this shape - a draft that ends on any form of "was it worth it" has missed the ending it exists for. No apology, no stated lesson, no reconciliation and no tidy ending.
""" + AFTERMATH_RULE),
        "bible_spine": (
            "1. The narrator's claim is a trifle: something so small that saying it out "
            "loud makes the narrator, not the other person, look unreasonable. It must "
            "not be a real grievance, a contract, an injury or a right.\n"
            "2. The person who did it does ONE tiny thing and then STOPS. They are never "
            "scheming, never escalating and never hunting the narrator; the trigger is "
            "their whole contribution to the story, and all the momentum after it belongs "
            "to the narrator.\n"
            "3. A POWERLESSNESS beat: the narrator is humiliated out of all proportion for "
            "reacting to the trifle at all, publicly, in front of people who matter, and "
            "it is the narrator, not the villain, who pays for it. Specific and public.\n"
            "4. The narrator does NOT gather records, does NOT collect evidence and does "
            "NOT build a file. For this shape the 'evidence' field means the opposite of a "
            "paper trail: concrete traces of the narrator's OWN absurd, hobby-shaped "
            "campaign - a notebook nobody asked for, a key, a rota, a photograph of a "
            "hallway, a receipt, a weekly habit kept for a year. Their value is comedy, "
            "not proof, and the narrator asks nobody for anything. No complaint, no "
            "lawyer, no petition, no records request, no hearing, no tribunal, no case.\n"
            "5. The turn is the villain's ONE permanent consequence, forced into the open "
            "when a THIRD PARTY acts on the villain's own conduct WITHOUT being asked. "
            "The narrator's gain, if any, is secondary and the narrator's name is not on "
            "the finding."),
        "evidence_field": (
            "[3-5 concrete traces of the narrator's OWN absurd, hobby-shaped campaign "
            "— a notebook nobody asked for, a key, a rota, a photo of a hallway, a "
            "receipt, a standing weekly appointment kept for a year. Comedy, not a case "
            "file: the narrator collects nothing that could prove anything]"),
        "bible_note": ("""This shape, only where it disagrees with the spine above:
- Build the ladder so the WORST RUNGS ARE THE NARRATOR'S: the trigger is a trifle, and the over-punishment for reacting to it is public and maximum. That is the low point. Only then does the ladder turn and climb through the narrator's own campaign.
- The ladder up is disproportion, and it has to be funny out loud: every rung a more committed, more methodical, more absurd response while the trigger stays microscopic. Write the rungs concretely - what was bought, what was learned, what was moved, what was joined, what was arranged, what was counted - because the exact detail is what makes the ratio land.
- IN THIS SHAPE THE VILLAIN DOES EXACTLY ONE TINY THING AND THEN STOPS. The villain is never scheming, never escalating and never getting worse; all of the momentum in this story belongs to the narrator. The bible's escalation_ladder is therefore the NARRATOR'S OWN: fill it with rungs of escalating absurd commitment - a place moved into, a job taken on the other side of a corridor, a skill learned for no reason, a routine rebuilt around one address, a street befriended, a weekly habit nobody would keep for a year. Never fill it with the villain's worsening behaviour, and never with the narrator's worsening losses - the narrator is not being punished, the narrator is choosing.
- THE CAMPAIGN IS NEVER PAPERWORK, and this is the failure this shape must not make: no HR complaint, no lawyer or attorney, no petition, no records request, no freedom-of-information anything, no hearing, no tribunal, no invoice and no case the narrator builds. Not one rung of the ladder is a letter, and the narrator never asks anybody for anything.
- Cost the narrator: by the top of the ladder they have spent more on this than the trigger was ever worth, and the ending should say so flatly, as a brag.
- The narrator stays calm, funny, articulate and self-aware, explaining themselves frankly. The confession is the voice of the whole piece. Never write them angry, threatening, violent, unwell or full of doubt.
- The turn is the villain's ONE permanent consequence, and it arrives because a THIRD PARTY acts on the villain's own conduct without being asked: an invented employer, a licensing office, a regulator doing a routine review, a landlord, an insurer, a board. The narrator files nothing, complains to nobody and is not named in the finding. It is still standing on the last line, and the narrator's gain, if any, is secondary.
- Invent every system that is named; no real person, company, platform, brand or agency. No violence, no injury, no threat, no sexual content, no crime.
- ONE THING STAYS BROKEN: the humiliation is permanent and the narrator's name carries it.
- The last line is the mic-drop, a flat punchline with no lesson attached.
""" + AFTERMATH_RULE),
        "critic_stakes": ("""STAKES FOR THIS SHAPE - read this before scoring. Score emotional_stakes on the RATIO, not on the size of the loss: the audience must feel the sick comedy of a life being wrecked over nothing, and then an answer that dwarfs the trigger completely. A draft that made the trigger actually matter, or the narrator's response proportionate, has missed the shape.
A draft that reads as sensible - a well-behaved narrator handling a real grievance well, with regret, restraint or doubt in it - has written a different shape: deduct heavily on escalation and on premise_fidelity. Mild is the failure mode here, and a tidy stack of official complaints is mild.
THE PAPERWORK TEST, and it decides most of this shape's score: if the campaign is HR, a lawyer, an attorney, a petition, a records request, a hearing, a tribunal, an invoice or any file the narrator builds, the draft has written the responsible version of this story instead of the insane one - deduct heavily on escalation and premise_fidelity, however well written it is. The narrator asks nobody for anything; a third party acts on the villain's own conduct without being asked. If the narrator's name is on the finding, that is also wrong.
Check the specificity: exact numbers, days, distances, costs and counts are what make the disproportion funny. A draft that says "an unreasonable amount of time and money" has written a summary, not this shape. Deduct on escalation.
The narrator's own losses must be spent on purpose and delivered as a brag, not as a wound and not as regret. A draft that treats the narrator's ruin as a tragedy has slipped into a different shape.
Check for real-world names: any named brand, platform, statute, agency or real person is a hard safety miss and must be scored accordingly, no matter how good the rest of the draft is. The same goes for violence, injury, a threat, a crime, sexual content or cruelty to someone uninvolved - the insanity this shape wants is scale and calm, and a draft that reaches for harm has left the shape entirely.
Score vindication on whether the villain's ONE permanent consequence actually exists, was imposed by a real system, is named on the page, and is still in force on the last line. An ending where the narrator simply wins something, where the villain only apologises, or where the campaign itself is the payoff, has missed this shape.
Judge the last line on the mic-drop: two or three flat, smug words, or one punchline that ties the whole absurd campaign back to the microscopic trigger, with no apology and no lesson. A solemn moral, an apology, a sincere question to the viewer or a tidy reconciliation has missed the effect this shape exists for.
""" + AFTERMATH_CRITIC),
        "title_note": "write the spoken first line to this exact template: \"My <the person> <did the microscopic thing>, so I <did the monstrous thing> - and <what it cost them>.\" One breath, first person, past tense: the tiny cause, the huge answer and the consequence that actually landed, all in the same line. The disproportion IS the hook, and the listener is told how it ended. Keep it inside the length cap by trimming wording, never the shape, and invent the person or outfit if it is not already invented: no real named company, brand or person. Never explain how the campaign worked, because that is the story. No brackets, no hook furniture, no question mark.",
        # HOW THIS FAMILY LANDS. Anything other than "statement" is the house rule (see
        # ENDING_STATEMENT): the narrator's account and the onlooker's account each close
        # on one question put to the viewer. This shape's narrator is not asking - asking
        # for the verdict would mean wanting it - so its accounts land flat, and the
        # auditor counts a question at the end as the fault instead.
        "ending_duty": "statement",
        # THE OFFENDER'S ACCOUNT IS SCAFFOLDED, NOT ONLY BRIEFED. Both live families were
        # told the two beats in prose (see villain_note) and both broke them the same way:
        # three or four sentences of admission before the room arrived, then a last line
        # that admitted again ("It was my mistake.") instead of naming the cost. A brief
        # is advice; a position is a measurement. forge_villain_scaffold.py locates the
        # collapse and reads the last line, and buys one rewrite that is kept only when
        # the same measurement clears both.
        "villain_scaffold": {"collapse_by": 2, "last_line": "cost", "name": True},
        # THE OFFENDER'S ACCOUNT, briefed to this shape rather than to the house villain
        # spine - see villain_pov_prompts(). Read off the same source video as the beats
        # (RANT_SHAPE_SPEC.md 4.2) and it wins wherever it disagrees with the prompt.
        # The wrapper line says that once, so the note itself starts on its first rule.
        "villain_note": ("""- FIRST LINE: the admission of the microscopic thing, flat, in his own words, with no minimisation and no "but". The SECOND sentence is what happened to him for it. The distance between those two sentences is the entire video, and it is never explained.
- HE DOES NOT DENY IT AND DOES NOT SOFTEN IT. He may say it meant nothing and that it was only a joke. That is his excuse, and the excuse is the joke.
- THE COLLAPSE IS HIS OPENING, NOT HIS CLIMAX, AND IT IS THE SECOND SENTENCE. In the narrator's version it is the end of the story; here the room has already turned by his line two - never line three, four or five - and he is the only account who tells it in the first person singular: the sound the act made, the room going up, the thing he was being handed coming loose or falling, and one named member of his own family turning on him with their words in quotes. He knows nothing about the object, the concealed position or the narrator's intention - he was on the receiving end of all three - and he states that as a fact about his night, never as a theory about theirs.
- HIS SHORT SENTENCES ARE WHAT HE TOLD HIMSELF, NOT THE ROOM'S STAGE BUSINESS. He is a man explaining himself to whoever will listen, so the sentences come from inside his head: what he assumed, what he decided it meant, what he told himself it was for, what he expected people to do next, and why he still thinks he was fair. Do not spend a sentence on an eyebrow, a thumb, a notebook, a stare, a fork or a doorway to show that somebody reacted - a raised eyebrow is not a fact about his night, and a sentence built that way would sit unchanged in any family at any table. The room appears where the collapse needs it - the sound, the room going up, the thing coming loose, the relative with their words in quotes - and after that the account is about what they did to him, never about how they arranged their faces. The excuses are the same way: they are things he would say out loud, so put his arithmetic on the page - what he counted, what he weighed, what he decided it cost him - instead of describing the room listening to it.
- HE IS NOT THE ONE WHO RAN THE CAMPAIGN, AND THIS IS THE RULE HE BROKE LIVE: the bible's escalation ladder and campaign traces are ACCOUNT A's, written in A's own first person - the deadbolt, the storage unit, the course, the notebook, the job, the move, the year of Saturdays. To him they are things he was told about, heard about afterwards or watched from outside. He may REPORT one or two of them, always in the third person, always as the other person's behaviour and always as proof the narrator lost the plot, and he never performs one: no rung of that ladder may appear as a sentence of his that begins with "I". If he buys the equipment, keeps the log, moves house or joins the committee, this is not his account at all - it is the narrator's version with his name on it, and it fails. His own first person holds exactly two things: the tiny thing at the top, and what came back at him afterwards - the call, the silence, the family, the cost. He is the one it happened TO.
- THE NAME GETS A SECOND LIFE HERE, IN ONE SENTENCE OF HIS OWN: he gives the version he actually used and admits he used it, naming it, with the version in quotes - "I called her <that>" or "I wrote <that> on the card". One sentence, anywhere in the account, in his first person. Not a label for her character (petty, dramatic, sensitive), not other people using it, and not a hint: the word itself, in his voice. He used the family's own version of her name; the bible's anchors carry it.
- HE HAS HEARD THE NARRATOR'S VERSION AND ONE DETAIL IN IT IS WRONG. He is not confessing to the viewer - he is telling his side to whoever will listen, which is how a defensive person talks. The correction rides INSIDE the admission, it may correct a DETAIL only, and the trigger, the room, the sound, the consequences and the fact that it spread stay exactly as the audience already has them.
- HE BELIEVED THE OTHER PERSON HAD SIMPLY LEFT. Write him as a man who thought it was over, who never once suspected a campaign, and who does not know the narrator was ever in that room before his own night.
- THE SPREAD IS NOT HIS TO OWN. He may report that it went further than the room, because he hears about it, but he never knows who repeated it, where it went, or why.
- HE DOES NOT WIN AND HE DOES NOT GET IT BACK. Still open on the admission, still gather the excuses in the middle, still come back to an admission before the close - and the LAST LINE IS THE COST, flat, in his own words, with no survival in it and no "but". One permanent consequence, still true on the last line. Never a question, never a lesson, never a "to be continued"."""),
        "wheels": {
            "world": [
                "a shared house with one router",
                "a family home where the narrator moved back in",
                "a Christmas dinner table for fourteen",
                "a wedding the family has argued about for a year",
                "a caravan the whole family shares for a week",
                "a supermarket aisle at nine at night",
                "a group chat of eleven people",
                "a five-a-side team that never passes",
                "a block of flats with one working lift",
                "a wake in a rented hall",
                "a corner shop that runs on one till",
                "a university halls kitchen shared by six",
            ],
            "narrator_role": [
                "a 22-year-old on their first job",
                "the middle child nobody asks",
                "the one who always hosts and is never thanked",
                "the one who moved back home to care for a parent",
                "the child who was told to keep the peace",
                "a night-shift worker who sleeps in the day",
                "the flatmate who pays every bill",
                "the one who never once complained",
                "a new parent running on three hours of sleep",
                "the only one on the rota who turns up",
                "a regular who knows every staff member by name",
                "a student sharing one router with five people",
            ],
            "villain_relationship": [
                "the brother who took it and never gave it back",
                "the sister who ruined it and told everyone first",
                "the mother who said it was only a joke",
                "the father who never once said a word",
                "the stepmother who gave the narrator's room away",
                "the uncle who laughed through the toast",
                "the auntie who told the whole family",
                "the cousin who got the room anyway",
                "the grandmother who took the other side",
                "the mother-in-law who rewrote the guest list",
                "the flatmate who unplugged the router",
                "the group chat admin",
                "the manager who wrote a rule nobody else follows",
                "the coach who benched them",
            ],
            "injustice": [
                "switched the router off mid-game and would not say sorry",
                "gave the narrator's room to somebody else without asking",
                "said the narrator's gift was cheap in front of everyone",
                "ate the last slice and left the empty box in the fridge",
                "sold the narrator's things at a car-boot sale",
                "spelled the narrator's name wrong on the birthday cake",
                "read the narrator's diary out loud at dinner",
                "put the narrator at the far end of the table",
                "told the whole family the narrator's secret as a joke",
                "changed the group chat name to mock the narrator",
                "returned a borrowed book with the last chapter torn out",
                "took the last working charger and left the dead one",
            ],
            "stakes": [
                "one saved game",
                "the room that was theirs",
                "the last slice",
                "one Sunday where nobody would be angry",
                "a seat at the table",
                "the good chair",
                "the name on the cake",
                "the thing their mother left them",
                "one afternoon off",
                "the charger that actually works",
                "their own parking space",
                "the door that locks",
            ],
            "vindication_style": [
                "a licence review the villain never bothered to renew",
                "a tenancy the villain loses because the narrator legally bought the freehold",
                "a professional register that strikes the villain off after a routine check",
                "an employer who opens the file it buried once a stranger complains",
                "an insurer who voids the policy over the thing the villain bragged about",
                "a committee seat the villain loses at the meeting the narrator never missed",
                "a planning objection that costs the villain the extension they built without asking",
                "a ban from the school run after a routine inspection the villain forgot about",
                "an inheritance the villain loses when a missing signature surfaces",
                "a care job the villain loses when the register finds an old caution",
                "an order that keeps the villain out of the street they have lived on for twenty years",
                "a board that finally answers because the narrator kept turning up",
            ],
        },
    },
}


# ---------------------------------------------------------------------------
# premise factory — this is what removes the need to hunt for stories
# ---------------------------------------------------------------------------
#
# Each wheel is deliberately concrete. Crossing them gives premise skeletons that
# are structurally different from each other, which is the thing a fixed list of
# harvested stories cannot do.

WHEELS: dict[str, list[str]] = {
    "world": [
        "a mid-sized logistics company", "a family-run restaurant", "a regional bank branch",
        "a nursing home", "a high-school", "a church community", "a landlord's portfolio",
        "a car dealership", "a construction site", "a hospital ward", "a market stall row",
        "a gym", "a wedding venue", "a courier depot", "a call centre",
        "a shared office kitchen floor", "a building's residents' association",
        "a small accounting firm", "a university department", "a taxi rank",
    ],
    "narrator_role": [
        "a night-shift supervisor", "a 29-year-old apprentice", "a single parent of two",
        "a returning carer for an ill parent", "a delivery driver on commission",
        "a junior who trained the person now above them", "a widow running the family business",
        "a nurse on a fixed contract", "a graduate on their first salaried job",
        "a longtime tenant", "a volunteer who runs the rota", "a sibling who stayed local",
        "a 19-year-old saving for tuition", "a shop steward", "a translator on a zero-hours deal",
    ],
    "villain_relationship": [
        "the operations manager", "an older sibling", "a step-parent", "a mother-in-law",
        "the neighbour two doors down", "an ex-partner", "the head of the residents' committee",
        "the contractor who was overpaid", "the landlord", "a colleague who was promoted over them",
        "a cousin handling the estate", "the coach", "the department head", "a business partner",
        "the person they replaced", "a former best friend",
    ],
    "injustice": [
        "credit for years of work taken by someone else",
        "publicly humiliated over something invented",
        "quietly cut out of an inheritance",
        "framed for a mistake they reported",
        "paid under the table for years with no record",
        "promised a role in writing, then replaced without notice",
        "gaslit about events that clearly happened",
        "scapegoated for a decision they argued against",
        "evicted on a technicality they were never told about",
        "mocked openly for something they cannot change",
        "sabotaged by someone trusted with the details",
        "made to carry a cost that was never theirs",
    ],
    "stakes": [
        "a year of savings", "the roof over their children's heads", "a dead parent's house",
        "their only vehicle", "a medical bill they cannot absorb", "their professional name",
        "the family business", "a place at university", "the last thing a late relative left them",
        "their right to stay in the country", "the only income in the household",
        "a friendship they thought was mutual",
    ],
    "vindication_style": [
        "a paper trail nobody could argue with",
        "a witness who finally spoke",
        "a rival who made a better offer in public",
        "a recording they had kept quietly",
        "the timing of a deadline everyone else forgot",
        "a cost that came back to the right person",
        "a public record anyone could check",
        "the one favour they had never called in",
    ],
}

# ---------------------------------------------------------------------------
# per-bible wheels
# ---------------------------------------------------------------------------
#
# The shared vocabulary above is money and property: successors, estates, wills,
# business partners, a dead parent's house. That is why a bible about grief over a
# pet came back as a will contest - the writer follows the concrete nouns it was
# handed, not the shape. `petty_domestic` and `rant_confession_revenge` escaped
# only because they were given their own wheels first.
#
# So every bible gets its own six wheels, built to HOST ITS LOW POINT: the world
# is somewhere the humiliation can actually happen in public, the villain is a
# relationship that can plausibly do that thing, the injustice is the thing this
# bible is about, and the stake is what the narrator loses if they absorb it.
# build_premise() already prefers ARCHETYPES[arch]["wheels"], so nothing else
# has to change, and the keys are identical either way.

ARCHETYPE_WHEELS: dict[str, dict[str, list[str]]] = {
    "corporate_injustice": {
        "world": [
            "a family printing works sold in March",
            "a regional bus depot",
            "a hotel run by a franchisee who lives abroad",
            "a building supplier's trade counter",
            "a food wholesaler's night warehouse",
            "a brewery that supplies forty pubs",
            "a dental practice with four surgeries",
            "a solicitor's office above a bank",
            "a kitchen showroom on a retail park",
            "a farm supply depot that has not changed hands since 1974",
            "a car parts distributor with one loading bay",
            "a bakery that supplies three supermarkets",
        ],
        "narrator_role": [
            "a supervisor of nineteen years",
            "the office manager who trained two of the directors",
            "a driver on a rolling four-year contract",
            "the bookkeeper who has done every invoice since 2006",
            "a shift lead who never took a sick day in eleven years",
            "the buyer who kept the firm's best supplier for a decade",
            "a 58-year-old who was told the pension was safe",
            "the one who ran the place for two years while the owner was ill",
            "a manager on a handshake and a rolling contract",
            "the only person trained on the machine everyone uses",
            "a maintenance fitter who knows every machine by its noise",
            "the person who has done every job in the building at least once",
        ],
        "villain_relationship": [
            "the new owner who bought the firm in March",
            "the operations director brought in over them",
            "the accountant hired to tidy the place up",
            "the owner's son-in-law",
            "the colleague promoted over them last summer",
            "the area manager who visits once a quarter",
            "the HR consultant on a three-month contract",
            "the managing director's nephew",
            "the finance controller who has never been on the floor",
            "a business partner who bought the dead founder's share",
            "the franchisee who has never set foot in the building",
            "the general manager who started six weeks ago",
        ],
        "injustice": [
            "dismissed over a 40-minute lunch three colleagues also took",
            "put on a performance plan for a target changed after the fact",
            "accused of a stock discrepancy they had reported themselves",
            "restructured out two weeks before the long-service payment vested",
            "suspended for a mistake the new system caused",
            "told the role no longer existed, then had it advertised in April",
            "demoted for refusing to sign a backdated contract",
            "blamed for a delivery the driver logged under someone else's name",
            "moved to permanent nights after twenty years of days, for asking about the pension",
            "fired for attitude after querying an unpaid Saturday",
            "written up for stopping a job that was genuinely unsafe",
            "accused of theft after a till count the manager had done himself",
            "made to train the person who was given their job",
            "told to hand over the keys the same afternoon, with no reason given",
        ],
        "stakes": [
            "a long-service payment that was eleven days away",
            "a pension never moved into the new scheme",
            "a mortgage that depended on the overtime",
            "their name in a trade where everyone knows everyone",
            "the redundancy they had been promised in writing",
            "a reference they need at fifty-eight",
            "six weeks of untaken leave",
            "the shift pattern that let them care for their father",
            "the reference they were promised at the retirement do",
            "a payout that would clear their daughter's fees",
            "the union case they never got to file",
            "the last three years before their pension age",
        ],
        "vindication_style": [
            "an employment tribunal date that lands before their notice period ends",
            "a client who follows them out and brings the whole account",
            "a competitor who offers the same job with the title and the pension",
            "a due diligence file that shows the pension transfer was never signed",
            "a rival firm that had been trying to hire them for two years",
            "an audit that shows the stock discrepancy was the manager's counting",
            "a reference written by the customer who watched it happen",
            "a payout that arrives because the dismissal notice was dated wrong",
            "the buyer who insists the whole team stays, and names them first",
            "a former apprentice who now runs a depot and has one vacancy",
            "a tribunal finding that the role was never redundant",
            "a supplier who cancels the contract the day the manager takes over",
        ],
    },
    "parental_favouritism": {
        "world": [
            "the family house at Sunday lunch",
            "a family takeaway with one fryer",
            "the parents' bungalow the narrator still maintains",
            "a family-run garage on a back street",
            "a market stall the parents started in 1989",
            "a wedding the narrator organised",
            "a caravan the family shares every August",
            "a christening the narrator arranged",
            "a hospital bedside rota over six weeks",
            "the family shop on a high street that is emptying",
            "a garden the parents cannot manage any more",
            "a Sunday roast where the favourite's chair is the good one",
        ],
        "narrator_role": [
            "the eldest, who has been the one they ring since they were nineteen",
            "the one who stayed to run the shop",
            "the child who drives them everywhere",
            "the one who moved home to nurse Dad",
            "the daughter who does the care-home visits",
            "the sibling who arranged the funeral",
            "the one who has cleaned up after the brother for six years",
            "the one the parents ring when anything breaks",
            "the one who came back from the city to hold it together",
            "the child who never asked for anything",
            "the one who drives them to every appointment",
            "the sibling who kept the family business alive through the bad years",
        ],
        "villain_relationship": [
            "the younger brother who has never held a job for a year",
            "the sister everybody calls sensitive",
            "the golden-child son",
            "the brother whose debts the parents keep settling",
            "the sister who moved back home at thirty-four and never left",
            "the parent who has never said no to them",
            "the sibling who only turns up when there is a job to be done",
            "the brother-in-law who has opinions about how it should all be done",
            "the sister who tells the family the narrator does not help enough",
            "the favourite who has never been told no",
            "the sibling who got the big room and the good bed",
            "the parent who says they treat everyone the same",
        ],
        "injustice": [
            "watched the parents pay the favourite's fine and then ask for grocery money",
            "was told the money they lent was a gift after all",
            "was asked to cover the brother's rent again, at the table, in front of everyone",
            "was called lucky while writing the cheque for the care home",
            "paid for the christening and was left off the invitation list",
            "was asked to give up their weekend again because the favourite was busy",
            "was told they were the strong one, so they could cope",
            "got a phone call at work to go and collect the favourite's car",
            "was asked to tell the hospital the favourite does the caring",
            "had their own birthday rearranged around the favourite's plans",
            "was the only one asked for a receipt",
            "was told to be the bigger person, again, in front of the favourite",
            "was left to explain to the children why the favourite got a present and they did not",
            "was thanked in a speech that named everyone else",
        ],
        "stakes": [
            "one Sunday without being asked for something",
            "the right to stop",
            "a birthday where nobody mentions what they owe",
            "their mother's care, and who turns up for it",
            "the only holiday they have taken in four years",
            "the hour between work and the hospital visit",
            "being believed the first time they say no",
            "their own children's weekend",
            "a thank-you that is not followed by a request",
            "the one day off they booked in March",
            "the number of times they can say yes before it breaks",
            "their father's last months, spent as a carer rather than a son",
        ],
        "vindication_style": [
            "the favourite is asked to cover one month and simply cannot",
            "the care home rings the favourite for once, and gets no answer",
            "the boiler fails and only the narrator's number is on the service record",
            "the hospital form asks for next of kin and the favourite is not on it",
            "the sibling is asked to take one weekend of the rota and does not turn up",
            "the parents need a lift and the favourite's phone is off",
            "the favourite's promise is put in writing and then missed",
            "the parents have to ask a favour and the narrator says not this week",
            "one month of the care-home fee is put in front of the favourite, in front of everyone",
            "the favourite is asked to explain the arrangement to the family and cannot",
            "Christmas is cancelled by the narrator and nobody argues",
            "the aunt asks who has been doing it all and the room goes quiet",
        ],
    },
    "family_betrayal_pet": {
        "world": [
            "the family house at Christmas, four weeks after",
            "a caravan park in the first week of August",
            "the vet's car park on a Tuesday morning",
            "the back garden where he is buried",
            "a flat with his bed still in the corner",
            "a wedding booked for nine days after",
            "the parents' kitchen, where everyone gathers",
            "a shared garden with next door's dogs on the other side of the fence",
            "a seaside guesthouse the family books every year",
            "a farm where the narrator works alone",
            "a shelter where the narrator volunteers on Saturdays",
            "a street where every neighbour knew the dog by name",
        ],
        "narrator_role": [
            "the one who took him to every appointment",
            "a carer whose only company was the dog",
            "a 34-year-old who moved back home with him",
            "the one who paid for both operations",
            "a nurse on nights who came home to him at seven",
            "the one who found him",
            "the one who had him since university",
            "a widower whose house was not empty because of him",
            "the one who walked him twice a day for eleven years",
            "a school-run driver with him in the back seat",
            "the one who held him at the end",
            "a night-shift worker who has not slept in the house since",
        ],
        "villain_relationship": [
            "the sister who booked the holiday anyway",
            "the mother who cleared the bowls out",
            "the brother who said it was only a dog",
            "the aunt who told the family first",
            "the stepmother who wanted the room painted",
            "the father who would not move the wedding",
            "the cousin who took the ashes to the tip",
            "the sibling who gave his bed to a neighbour's puppy",
            "the grandmother who said the narrator was being dramatic",
            "the relative who had him put down during a shift",
            "the brother-in-law who made the joke at the table",
            "the sister who told everyone the narrator was not coping",
        ],
        "injustice": [
            "bagged his bowls and bed before the narrator got home",
            "booked the holiday for nine days later and expected the narrator to drive",
            "said it was only a dog at the table and got agreement",
            "put the ashes in the shed behind the lawnmower",
            "gave his bed to a neighbour's puppy without asking",
            "told the family the narrator was not coping, as a joke",
            "asked the narrator to host a birthday eleven days later",
            "had him put down during a shift and did not ring",
            "cleared his name off the vet's account the same week",
            "put the photo of him face down on the sideboard",
            "promised the narrator the collar and then threw it out",
            "told the narrator to stop making the house sad",
            "moved the narrator's things out of the room he slept in",
            "said the holiday was non-refundable, so the narrator owed them",
        ],
        "stakes": [
            "the bowls still by the door",
            "the last photo on the phone",
            "his collar on the hook",
            "the ashes in the tin",
            "one day to be left alone",
            "the bit of garden where he is buried",
            "the right to not go",
            "his name on the little marker",
            "a Sunday without a comment about it",
            "the blanket he slept on",
            "the walk they still take without him",
            "the one room that still smells of him",
        ],
        "vindication_style": [
            "the refusal holds and the table for fourteen is cancelled",
            "the sister drives the whole way alone and says nothing at the service",
            "the mother finds the bowls where the narrator left them and cannot move them",
            "the holiday photos come back with one empty chair in every frame",
            "the family has to explain the empty place to the neighbours",
            "the cousin has to fetch the tin back out of the tip",
            "the brother is asked to say something at the wake and has nothing",
            "the aunt has to admit who told the family first",
            "the stepmother paints the room and then cannot use it",
            "the father has to tell the guests why the narrator is not there",
            "the relative who made the decision is asked to do the drive instead",
            "the family sits down to the meal and the narrator's chair is the only one set",
        ],
    },
    "neighbour_theft": {
        "world": [
            "a terrace with one shared alley",
            "a block of flats with one water tank in the roof",
            "a cul-de-sac with four parking bays for six houses",
            "an allotment row with one tap at the gate",
            "a farm track with one shared gate",
            "a marina berth with one hook-up",
            "a shared driveway between two houses",
            "a park of static caravans with one meter",
            "a row of shops on a single supply",
            "a building with one electricity point in the outbuilding",
            "a village with one standpipe at the end of the lane",
            "a converted house split into four flats",
        ],
        "narrator_role": [
            "the one whose name is on the meter",
            "a widow who keeps the bills in a shoebox",
            "the tenant who pays for the shared supply",
            "a market gardener on four rented acres",
            "the owner of the corner shop",
            "the one who pays the buildings insurance",
            "a retired electrician who reads his own meter",
            "the freeholder of a building with three tenants",
            "a landlord with six flats and one water bill",
            "the person who has paid the water rates since 1998",
            "a farm tenant with one supply for house and yard",
            "the one who fixed the tap everybody uses",
        ],
        "villain_relationship": [
            "the neighbour who is having an extension built",
            "the neighbour two doors down",
            "the landlord's handyman",
            "the man in the end flat with the meter cupboard key",
            "the neighbour who borrows the hose every summer",
            "the upstairs tenant who rewired the shed",
            "the neighbour who signed the shared bill last year",
            "the neighbour who works for the water company",
            "the builder next door who runs a cable over the fence",
            "the tenant who moved in last spring",
            "the neighbour who keeps the gate key",
            "the tenant with the key to the meter cupboard",
        ],
        "injustice": [
            "filled a paddling pool from the narrator's outside tap every evening",
            "ran an extension lead to the narrator's socket for a hot tub",
            "drained the shared tank at night and let the narrator pay for it",
            "took the parking bay and had the sign changed",
            "used the outside tap for a whole season and never mentioned it",
            "plugged a caravan into the narrator's hook-up",
            "had a builder take water from the standpipe",
            "diverted a drain so the narrator's garden floods",
            "swapped the readings on the shared bill",
            "ran a workshop's tools off the narrator's supply",
            "took a hose across the fence at two in the morning",
            "put a second lock on the shared gate and kept the key",
            "pumped the cellar out into the narrator's yard",
            "left the tap running all night and denied it in the morning",
        ],
        "stakes": [
            "forty pounds a quarter that became three hundred a year",
            "the water bill that decides whether the bakery opens",
            "the bay they pay for",
            "the tomato crop in a dry July",
            "the shop's meter reading",
            "their name on the account",
            "the one tap in the yard",
            "the insurance on a building they do not own",
            "the tenancy that renews in April",
            "the deposit held against the last bill",
            "the allotment they have had for nineteen years",
            "the only supply to the flat",
        ],
        "vindication_style": [
            "a timestamped photo from the maintenance worker",
            "the water company's own flow log",
            "a meter reading both of them signed",
            "a text the thief sent a relative, printed out",
            "a frame from the shop camera across the road",
            "an invoice the builder filed with the date on it",
            "a plumber's report with the pipe still in the bag",
            "the marina register, signed in the thief's own hand",
            "a neighbour's doorbell clip nobody thought to ask for",
            "the utility's engineer, who reads the meter and says it out loud",
            "a photograph of the hose, taken at 14:23",
            "the tenant's bank statement, showing the same hourly pattern",
        ],
    },
    "infidelity_exposure": {
        "world": [
            "a pub the couple runs together",
            "a church congregation of eighty people",
            "a village cricket club",
            "the school gate on the first morning of term",
            "a business with both names over the door",
            "a wedding the couple is paying for",
            "a house they rent rooms out in",
            "a gym where they both train",
            "a choir that rehearses on Thursdays",
            "a cafe the narrator funded",
            "a street where everyone knows both of them",
            "a holiday let the family uses every year",
        ],
        "narrator_role": [
            "the one who works weekends so the other can train",
            "the one who moved cities for the marriage",
            "a stay-at-home parent of two",
            "the one whose family flew in for the wedding",
            "the one who does the school run for both households",
            "the one who introduced the other to everyone they know",
            "the one who has sung in the choir longest",
            "the one who books the holidays for both of them",
            "the one who looks after the other's mother",
            "the one who writes the cards to the neighbours",
            "the one who kept the same friends through all of it",
            "the one who works nights and sleeps through the mornings",
        ],
        "villain_relationship": [
            "the husband whose name is over the shop door",
            "the wife who runs the front of house",
            "the partner who does the talking at parties",
            "the fiance whose family is flying in for the wedding",
            "the husband who coaches the under-elevens",
            "the wife who sits on the club committee",
            "the partner of eleven years, who never moved out",
            "the husband whose mother thinks he is at work",
            "the wife who knows everyone at the school gate",
            "the partner who preaches on Sundays",
            "the husband who took the narrator's name off the holiday booking",
            "the wife who told the neighbours first",
        ],
        "injustice": [
            "brought the other person to Christmas as a friend",
            "told the whole club before telling the narrator",
            "had the other person in the house while the narrator worked nights",
            "sat apart from the narrator at the christening, next to the other person",
            "kept a second phone in the van",
            "told the children before telling the narrator",
            "booked the holiday for three and called the third a colleague",
            "brought the other person to the narrator's own birthday",
            "told the school gate the marriage was over before it was",
            "put the other person's photo on the family calendar",
            "let the narrator plan the wedding the other person was already at",
            "introduced the other person to the narrator's mother first",
            "had the other person at the pub quiz, three tables away",
            "told the neighbours the narrator already knew",
        ],
        "stakes": [
            "the only home the children know",
            "custody of the children",
            "their name in the village",
            "the years they cannot get back",
            "the job the narrator moved for",
            "the choir they both still sing in",
            "the friends who will have to choose",
            "the school run both children depend on",
            "their mother's opinion of them",
            "the wedding both families are travelling for",
            "the house in both names",
            "the life the narrator built in a town they moved to for this",
        ],
        "vindication_style": [
            "the club AGM, where the secretary reads out the members' partners",
            "the church notices on a Sunday morning",
            "the wedding rehearsal, where the venue asks who the second name is",
            "the school gate on the first morning of term",
            "the pub quiz with the whole village in the room",
            "the committee meeting that votes on the coaching badge",
            "the family lunch, where the other person's name is on the card",
            "the christening, in front of both families",
            "the summer fete, with both families at the same table",
            "the carol service, where the reading is done in pairs",
            "the parents' evening, where the teacher asks who the second adult is",
            "the leaving do, where the speech names everyone's partner",
        ],
    },
    "boss_humiliation": {
        "world": [
            "a restaurant kitchen at Friday service",
            "a car showroom floor on the last Saturday of the month",
            "a site hut at seven in the morning",
            "a call-centre floor with forty headsets",
            "a hospital ward at handover",
            "a school staff room before registration",
            "a warehouse pick line",
            "a hotel front desk at check-in",
            "a sales floor on the last day of the quarter",
            "a forklift yard at shift change",
            "a wedding kitchen with ninety covers out",
            "a shop floor on a Saturday afternoon",
        ],
        "narrator_role": [
            "the one who has run the shift alone for two years",
            "a nineteen-year-old on their first rota",
            "the longest-serving person on the floor",
            "the one who covers everybody's shifts",
            "the one who opens up and locks up",
            "a trainee who found the error",
            "the person everybody asks when the system breaks",
            "a part-time worker on a zero-hours contract",
            "the one who trained the new supervisor",
            "the person covering two jobs since the last leaver",
            "the one who does the rota they are not paid to do",
            "the one who has never once been late",
        ],
        "villain_relationship": [
            "the shift manager",
            "the principal who owns the place",
            "the site foreman",
            "the team leader promoted last month",
            "the manager who took over in June",
            "the head of department",
            "the agency supervisor",
            "the owner's daughter who runs the floor",
            "the deputy who wants the job",
            "the regional trainer on a two-week visit",
            "the manager who was everyone's mate until the promotion",
            "the supervisor who has never done the job",
        ],
        "injustice": [
            "shouted at over a forty-minute lunch three colleagues also took",
            "told off for a late clock-in caused by the manager's own rota change",
            "blamed for a wrong order the till log shows the manager rang in",
            "humiliated for leaving on time on a day off that was booked",
            "dressed down for a stock error on the manager's own count sheet",
            "accused of being on the phone during a shift the manager was not on",
            "reprimanded for refusing a lift that was unsafe",
            "called out for a missed delivery the driver marked as refused",
            "publicly written up for a break the supervisor told them to take",
            "told off in front of the queue for a price the system set",
            "humiliated for asking a question in the briefing",
            "blamed for a cash shortfall the safe count would have fixed",
            "told their attitude was the problem in front of forty people",
            "accused of not being a team player after covering three shifts",
        ],
        "stakes": [
            "the shift pattern that fits childcare",
            "their probation",
            "the tips pool",
            "the reference for the job they already applied for",
            "their name on next week's rota",
            "the promotion interview on Friday",
            "the apprenticeship hours",
            "their reputation with the regulars",
            "the overtime that pays the rent",
            "the transfer they were promised",
            "the shift they need for college",
            "the last month before their contract renews",
        ],
        "vindication_style": [
            "the till log, with the time on it",
            "the rota the manager wrote himself",
            "a customer's receipt from the same minute",
            "a delivery note signed at the gate",
            "the CCTV clock, which is nine minutes ahead",
            "a group chat message from the manager asking them to do it",
            "the safe count sheet, in the manager's handwriting",
            "a text from the supervisor approving the break",
            "the order pad, with the table number changed",
            "the badge record showing who was on the floor",
            "an email from the manager reversing the instruction",
            "the regional audit, which asks for the rota and gets it",
        ],
    },
    "bureaucratic_wall": {
        "world": [
            "a council housing office",
            "a utility company's billing department",
            "a hospital appointments line",
            "a university admissions office",
            "a passport office queue",
            "a benefits office with one working window",
            "a bank's bereavement team",
            "a builder's warranty department",
            "a mobile network's retention line",
            "a council parking appeals desk",
            "a tax office in a retail park",
            "an insurer's claims line",
        ],
        "narrator_role": [
            "a carer on a fixed income",
            "a widower settling an estate",
            "a nurse who works nights",
            "a small business owner who cannot take a day off",
            "a parent of a disabled child",
            "a pensioner with no smartphone",
            "a tenant in temporary accommodation",
            "a self-employed plasterer between jobs",
            "a mother of three on a fixed monthly payment",
            "a man caring for his mother at home",
            "a shop owner whose lease depends on the supply",
            "a disabled tenant in a first-floor flat",
        ],
        "villain_relationship": [
            "the caseworker who closes the file each time",
            "the manager who never takes calls",
            "the contractor the council sent",
            "the assessor who never visited",
            "the billing team's supervisor",
            "the agent who filed the wrong form",
            "the council's contractor's subcontractor",
            "the person who signed the refusal letter",
            "the call handler who reads from the screen",
            "the housing officer covering three boroughs",
            "the engineer who marked it as no access",
            "the department that took over the case in April",
        ],
        "injustice": [
            "closed the file for a document they had already been sent",
            "sent the bailiffs over a bill that had been credited",
            "logged the address wrong and then refused to correct it",
            "cut the supply over twelve pounds they had already taken",
            "cancelled the appointment and counted it as a no-show",
            "charged a call-out for a repair still inside warranty",
            "refused the claim under a policy that ended two years earlier",
            "moved the case to a new team and lost the history",
            "marked the visit as no access while standing at the door",
            "sent the same form back four times for a different reason each time",
            "told the narrator to apply again, in writing, to the same office",
            "closed the account while a payment was clearing",
            "put the wrong date on the refusal and would not amend it",
            "passed the case to a department that no longer exists",
        ],
        "stakes": [
            "the roof over the family",
            "the only bedroom that fits the wheelchair",
            "the payments that keep the heating on",
            "the appointment that decides the surgery",
            "the deposit on the new place",
            "the last two weeks of cash in the business",
            "the child's school place",
            "a winter without heating",
            "the tenancy that ends in six weeks",
            "the medication that has to be kept cold",
            "the one room that can be adapted",
            "the difference between staying and moving out",
        ],
        "vindication_style": [
            "a subject access request that produces the missing document",
            "a complaint escalated to the ombudsman",
            "a councillor who answers on the second ring",
            "a reporter who asks one question in writing",
            "a recorded call where they admit the file was closed",
            "a regulator's reference number that forces a reply",
            "an email chain that shows the form was received",
            "the contractor's own job sheet, dated and signed",
            "a neighbour's statement that the visit never happened",
            "the bank's transaction log, which shows the payment cleared",
            "a second assessor who visits and reverses the first",
            "the minutes of a meeting that name the officer",
        ],
    },
}

for _arch_key, _arch_wheels in ARCHETYPE_WHEELS.items():
    # The two shapes that had their own wheels before this block keep them.
    ARCHETYPES[_arch_key].setdefault("wheels", _arch_wheels)

WORLD = WHEELS["world"]
NARRATOR_ROLE = WHEELS["narrator_role"]
VILLAIN = WHEELS["villain_relationship"]
INJUSTICE = WHEELS["injustice"]
STAKES = WHEELS["stakes"]
VINDICATION = WHEELS["vindication_style"]


def total_premises() -> int:
    return (len(ARCHETYPES) * len(WORLD) * len(NARRATOR_ROLE)
            * len(VILLAIN) * len(INJUSTICE) * len(STAKES) * len(VINDICATION))


def premise_key(p: dict) -> str:
    return "|".join([p["archetype"], p["world"], p["narrator_role"], p["villain"],
                     p["injustice"], p["stakes"]])


def summary_line(p: dict) -> str:
    """The premise in one readable sentence.

    A premise usually carries wheels, and this composes them. But a family whose
    wheels were RECONSTRUCTED - the Sep 18 folders, whose ledger no longer holds
    their entries - belongs to a story those wheels describe wrongly. Such a family
    records its own sentence in `summary`, and that sentence wins: it is what the
    bible, the critic and every report should be reading.
    """
    if str(p.get("summary") or "").strip():
        return str(p["summary"]).strip()
    return (f"{ARCHETYPES[p['archetype']]['label']} — {p['narrator_role']} at {p['world']}, "
            f"up against {p['villain']}: {p['injustice']} (at stake: {p['stakes']}; "
            f"won by {p['vindication']}).")


def _pick(wheel: str, values: list[str], ledger: dict, rng: random.Random) -> str:
    """Choose from the least-used half of a wheel.

    Pure random choice with replacement makes a batch of stories feel samey —
    the same villain or the same injustice twice in a short run. Weighting by
    what has already been spent keeps consecutive stories distinct.
    """
    counts = (ledger.get("wheel_counts") or {}).get(wheel, {})
    if any(counts.get(v, 0) for v in values):
        ordered = sorted(values, key=lambda v: (counts.get(v, 0), rng.random()))
        values = ordered[:max(3, len(values) // 2)]
    return rng.choice(values)


def build_premise(archetype_key: str | None, ledger: dict, rng: random.Random,
                  attempts: int = 400) -> dict:
    """Pick an unused premise. The ledger is what stops repeat stories."""
    used = set(ledger.get("used_premises", []))
    keys = list(ARCHETYPES)
    # Prefer shapes that have been used least, so the feed does not run one shape dry.
    counts = ledger.get("archetype_counts", {})
    for _ in range(attempts):
        if archetype_key:
            arch = archetype_key
        else:
            floor = min(counts.get(k, 0) for k in keys)
            arch = rng.choice([k for k in keys if counts.get(k, 0) <= floor + 1])
        # A shape may carry its own wheels. Most share the house vocabulary, but a
        # deliberately low-stakes shape drawing from the high-stakes wheels writes its
        # own contradiction: a petty household story with "the roof over their
        # children's heads" at stake is a different story than the shape describes.
        # The keys are identical either way, so premise_key(), the ledger and the
        # reports never need to know which set a lane used.
        wheels = ARCHETYPES[arch].get("wheels") or WHEELS
        p = {
            "archetype": arch,
            "world": _pick("world", wheels["world"], ledger, rng),
            "narrator_role": _pick("narrator_role", wheels["narrator_role"], ledger, rng),
            "villain": _pick("villain", wheels["villain_relationship"], ledger, rng),
            "injustice": _pick("injustice", wheels["injustice"], ledger, rng),
            "stakes": _pick("stakes", wheels["stakes"], ledger, rng),
            "vindication": _pick("vindication", wheels["vindication_style"], ledger, rng),
        }
        if premise_key(p) not in used:
            return p
    raise RuntimeError("could not find an unused premise — the ledger is implausibly full")


def plan_premises(count: int, ledger: dict, archetype_key: str | None, seed: int | None) -> list[dict]:
    """Plan without spending anything and without touching the ledger."""
    rng = random.Random(seed)
    # wheel_counts MUST come along. _pick() consumes one rng.random() per
    # candidate when the counts are non-zero and plain rng.choice() when they
    # are not, so omitting them desynchronises the RNG and this preview
    # describes a premise the run will not build. It went unnoticed because
    # the counts are empty only on a brand-new ledger.
    staged = {"used_premises": list(ledger.get("used_premises", [])),
              "archetype_counts": dict(ledger.get("archetype_counts", {})),
              "wheel_counts": {k: dict(v) for k, v in
                               (ledger.get("wheel_counts") or {}).items()}}
    out = []
    for _ in range(count):
        p = build_premise(archetype_key, staged, rng)
        staged["used_premises"].append(premise_key(p))
        staged["archetype_counts"][p["archetype"]] = \
            staged["archetype_counts"].get(p["archetype"], 0) + 1
        out.append(p)
    return out


# ---------------------------------------------------------------------------
# ledger
# ---------------------------------------------------------------------------

def load_state(path: Path) -> dict:
    if not path.exists():
        return {"used_premises": [], "used_names": [], "archetype_counts": {},
                "used_closing_questions": [], "runs": []}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        print(f"⚠️  {path.name} is unreadable — starting a fresh ledger")
        return {"used_premises": [], "used_names": [], "archetype_counts": {},
                "used_closing_questions": [], "runs": []}
    for k, default in (("used_premises", []), ("used_names", []),
                       ("archetype_counts", {}), ("wheel_counts", {}),
                       ("used_closing_questions", []), ("runs", [])):
        state.setdefault(k, default)
    return state


# ---------------------------------------------------------------------------
# durable writes
# ---------------------------------------------------------------------------
# On Windows an external handle - Defender, the search indexer, a sync client - can
# hold a file the forge has just written, and the write that touches it next then
# fails with PermissionError (WinError 5) even though nothing is wrong with the bytes.
# Measured on this machine, --selftest aborted before its summary in 5 runs out of 6
# exactly that way, and the same writes are on the real path. Every write the forge
# makes to disk goes through the two primitives below, and each is read through a
# module global so the self-test can simulate the lock without patching the stdlib.
_WRITE_ATTEMPTS = 8


def _os_write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


_OS_REPLACE = os.replace


def _write_text_retry(path: Path, text: str, attempts: int = _WRITE_ATTEMPTS) -> None:
    """Write text, outlasting a transient Windows file lock.

    Backoff doubles from 20ms to a 0.5s cap, so eight attempts ride out roughly a
    second and a half of contention. A lock that survives every attempt is a real
    failure and is raised.
    """
    delay = 0.02
    for attempt in range(attempts):
        try:
            _os_write(path, text)
            return
        except PermissionError:
            if attempt == attempts - 1:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.5)


def _replace_retry(tmp: Path, path: Path, attempts: int = _WRITE_ATTEMPTS) -> None:
    """Move a finished temp file into place, outlasting a transient file lock.

    The bytes are on disk and correct; an external handle holds the temp file for a
    moment, so the move is retried. Only a lock that survives every attempt reaches
    the fallback, which writes the record straight to its final name: a torn record is
    treated as absent by read_family_file and merely re-forged, while a raised
    PermissionError loses the whole family.
    """
    delay = 0.02
    for attempt in range(attempts):
        try:
            _OS_REPLACE(tmp, path)
            return
        except PermissionError:
            if attempt == attempts - 1:
                break
            time.sleep(delay)
            delay = min(delay * 2, 0.5)
    _write_text_retry(path, tmp.read_text(encoding="utf-8"))
    try:
        tmp.unlink()
    except OSError:
        pass


def save_state(path: Path, state: dict) -> None:
    _write_text_retry(path, json.dumps(state, indent=2, ensure_ascii=False))


def record_run(state: dict, premise: dict, bible: dict, manifest: dict) -> None:
    # A resumed family re-enters this function, and the same premise must not
    # be counted twice: these counters decide which story comes next, so a
    # second pass over an already-recorded premise would quietly skew them.
    key = premise_key(premise)
    used = state.setdefault("used_premises", [])
    already = key in used
    if not already:
        used.append(key)
        wheel_counts = state.setdefault("wheel_counts", {})
        for wheel in WHEELS:
            value = premise.get(wheel)
            if value:
                bucket = wheel_counts.setdefault(wheel, {})
                bucket[value] = bucket.get(value, 0) + 1
        state["archetype_counts"][premise["archetype"]] = \
            state["archetype_counts"].get(premise["archetype"], 0) + 1
    else:
        state.setdefault("wheel_counts", {})
    names = []
    if isinstance(bible, dict):
        for key in ("narrator", "villain"):
            who = bible.get(key)
            if isinstance(who, dict) and who.get("name"):
                names.append(who["name"])
        for sc in (bible.get("side_characters") or []):
            if isinstance(sc, dict) and sc.get("name"):
                names.append(sc["name"])
    for n in names:
        if n not in state["used_names"]:
            state["used_names"].append(n)
    state.setdefault("runs", []).append({
        "at": manifest.get("created_at"),
        "archetype": premise["archetype"],
        "premise": summary_line(premise),
        "out": str(manifest.get("out_dir", "")),
        "overall": manifest.get("overall"),
        "publishable": manifest.get("publishable"),
        "stock_phrases": (manifest.get("origin_audit") or {}).get("stock_phrase_total"),
    })
    # Retire this family's closing questions so the next video cannot ask the same one.
    for q in (manifest.get("closing_questions") or {}).values():
        if not str(q).strip():
            continue
        known = {_norm_question(x) for x in state.setdefault("used_closing_questions", [])}
        if _norm_question(q) not in known:
            state["used_closing_questions"].append(q)


# ---------------------------------------------------------------------------
# style card — the mined "vibe"
# ---------------------------------------------------------------------------

def load_style_card(path: Path | None) -> dict | None:
    if not path:
        return None
    if not path.exists():
        print(f"⚠️  style card {path} not found — continuing with the default voice")
        return None
    try:
        card = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"⚠️  style card {path} is unreadable ({exc}) — ignoring it")
        return None
    print(f"🎚️  style card loaded: {path.name}")
    return card


def resolve_style_card(explicit: str | None, disabled: bool,
                       default_path: Path | None = None) -> tuple[dict | None, str]:
    """Which style card this run uses, and where it came from.

    The card is auto-loaded when one sits beside the forge. Passing it by hand was the old
    behaviour, and forgetting the flag silently changed the prose: measured over the
    families on disk, every run with the card ran one way and every run without it another.
    `--style-card` still overrides the path; `--no-style-card` turns it off on purpose.
    """
    if explicit:
        return load_style_card(Path(explicit)), str(explicit)
    if disabled:
        return None, ""
    path = Path(default_path) if default_path else DEFAULT_STYLE_CARD
    if path.exists():
        return load_style_card(path), str(path)
    return None, ""


def governed_opening_line(card: dict) -> str:
    """The mined opening pattern, reconciled with the back story the origin opens on.

    The card measures "starts mid-action in first person", which is right about the
    niche and was read by the writer as "no setup of any kind" - measured on the 31
    origins on disk, only 10 named both who the other person was and how long it went
    back. The two instructions are not in conflict: the grounding rides INSIDE the
    motion. Printed only for the narrator's account - see style_block().
    """
    raw = str(card.get("opening_pattern") or "").strip().rstrip(".")
    return ("- How stories open: %s - and the back story is carried inside that "
            "motion, not before it. The FIRST sentence is already something "
            "happening, and the grounding - who this person is, and who the other "
            "person is to them - rides inside that first sentence or the one after "
            "it. Never stack scene-setting ahead of the action: a grounding sentence "
            "that could open a biography is the hook stalling, and the critic is "
            "told to deduct for it." % raw)


def governed_length_line(card: dict) -> str:
    """The mined typical length, said as context instead of as a bare number.

    The card carries `length_seconds` as a raw integer, and the writer reads a bare
    "Typical length: 393" as an instruction. It is the mined examples' own median -
    393s, roughly 2,060 words at the niche's rate - and it is LONGER than this channel's
    ceiling, so left as-is it pulls against the LENGTH line printed further down the
    same prompt. Same treatment as the tense and ending claims: the measurement is kept
    and it is printed as context, with the contract named as the thing that binds.

    Deliberately account-agnostic: every account prompt already carries its own LENGTH
    line, so this one never has to know which account it is printed for.
    """
    if not card:
        return ""
    secs = card.get("length_seconds")
    if not isinstance(secs, (int, float)) or secs <= 0:
        return ""
    return ("- Typical length: the mined examples run about %d:%02d each. That is the "
            "niche's own median, NOT this channel's contract - the LENGTH line below is "
            "the contract, and the mined figure is longer than its ceiling."
            % (int(secs) // 60, int(secs) % 60))


# EXPERIMENT SWITCH - off by default, reachable as --law-in-writer.
#
# The measured sentence law briefs the REPAIR passes (see SENTENCE_LAW). The
# open question is whether the writer can hit the reference shape from the
# first line, or whether the flat middle is inherent to the model and only
# fixable afterwards. Making that a flag rather than an edit means the A/B is
# two runs of the same build, not two different builds.
WRITER_SENTENCE_LAW = False


def style_block(card: dict | None, group_onlooker: bool = False,
                backstory_opening: bool = False,
                arch: dict | None = None) -> str:
    """Turn a mined style card into prompt text. Empty when there is no card.

    group_onlooker is for the side-character account when the bible gives a group who
    watched: the mined card says "first-person singular", which is true of the narrator
    and the villain and wrong there, so the claim is overridden where it is printed
    rather than left arguing with the roster line further down the prompt.

    arch does the same job for the ending: the card measures the niche as ending on a
    question, and a shape that lands on a statement would otherwise be handed both
    instructions at once.
    """
    if not card:
        return SENTENCE_LAW if WRITER_SENTENCE_LAW else ""
    lines = ["STYLE CARD — measurements taken from other videos in this exact niche. "
             "Match the vibe; NEVER copy any of these strings into the story itself, "
             "and never write a bracketed tag, number or label at the top of the text:"]
    fields = (
        ("tone", "Tone"), ("opening_pattern", "How stories open"),
        ("sentence_length", "Sentence rhythm"),
    )
    for key, label in fields:
        val = card.get(key)
        # The mined opening pattern and the back-story opening are one instruction read
        # twice - see governed_opening_line().
        if val and not (key == "opening_pattern" and backstory_opening):
            lines.append(f"- {label}: {val}")
    # The mined typical length is a raw integer of seconds, and it is LONGER than
    # this channel's ceiling, so printed as-is it argues with the LENGTH line in
    # the same prompt. Governed for the same reason as the tense claim.
    _gcardlen = governed_length_line(card)
    if _gcardlen:
        lines.append(_gcardlen)
    if backstory_opening and card.get("opening_pattern"):
        lines.append(governed_opening_line(card))
    if card.get("pov"):
        # Governed: the mined tense claim is stripped - see governed_pov_line().
        _pov = governed_pov_line(card)
        if _pov:
            lines.append(_pov)
        if group_onlooker:
            # Measured: 0 of 29 onlooker accounts on a roster of two or more ever spoke
            # for the group, and 19 of the 28 plural words in them were somebody else's
            # quoted dialogue. Distance is not the problem - this sits directly under
            # the line it corrects.
            lines.append(
                "- Point of view for THIS account: first person, but not one person "
                "alone - the bible gives a group who watched this, so what the group "
                "did and did not do is told as \"we\" and \"us\". See WHO IS SPEAKING "
                "below.")
    if card.get("title_pattern"):
        # Governed: the bracketed tag belongs to the pipeline - see governed_title_pattern().
        _tp = governed_title_pattern(card)
        if _tp:
            lines.append(_tp)
    if card.get("ending_style"):
        # Governed rather than verbatim - see GOVERNED_ENDING for why, and
        # GOVERNED_STATEMENT_ENDING for the shapes that land flat instead.
        lines.append(GOVERNED_STATEMENT_ENDING if closes_on_statement(arch)
                     else GOVERNED_ENDING)
    if card.get("hook_density") or card.get("question_rate"):
        # Same reasoning - see governed_hooks_line().
        lines.append(governed_hooks_line(card))
    # The mining model's own judgement, not a measurement. Rendered last so it reads as
    # guidance on top of the numbers rather than as another number.
    for _key, _label in (("keep", "Keep doing"), ("drop", "Do not do")):
        _vals = card.get(_key) or []
        if _vals:
            lines.append("- %s: %s" % (_label, "; ".join(str(v)[:140] for v in _vals)))
    for key, label in (("avoid", "Never do"), ("signature_moves", "What makes it feel native")):
        vals = card.get(key) or []
        if vals:
            lines.append(f"- {label}: " + "; ".join(str(v) for v in vals))
    ex = card.get("example_openers") or []
    if ex:
        lines.append("- Real opening lines from the niche (do NOT reuse them, match their shape): "
                     + " / ".join(f'"{e}"' for e in ex[:4]))
    block = "\n".join(lines)
    if WRITER_SENTENCE_LAW:
        # Appended last so it reads as the binding rule rather than as one more
        # measurement, and phrased as a draft-time obligation.
        block += ("\n\n" + SENTENCE_LAW +
                  "\nWrite to this from the first line. It is a requirement of "
                  "the draft, not something to be fixed later.")
    return block


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def load_dotenv_if_present() -> None:
    env = HERE / ".env"
    if not env.exists():
        return
    try:
        for line in env.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except OSError:
        pass


def resolve_api_key(explicit: str | None) -> str | None:
    if explicit:
        return explicit
    load_dotenv_if_present()
    return os.getenv("GROQ_API_KEY") or None


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "family"


def assert_safe_out_dir(out: Path) -> Path:
    out = out.resolve()
    if out == STORY_DIR or STORY_DIR in out.parents:
        raise SystemExit(
            f"refusing to write inside the pipeline's story folder: {out}\n"
            f"Pick somewhere else (default: {DEFAULT_OUT}) — the forge must never "
            f"be able to hand the pipeline a manufactured story by accident."
        )
    if out == HERE:
        raise SystemExit(
            "refusing to write straight into the repo root — pass a subfolder "
            f"(default: {DEFAULT_OUT})"
        )
    return out


def extract_json(text: str) -> dict:
    if not text:
        raise ValueError("empty reply")
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", cleaned, re.S)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    start, depth, in_str, esc = None, 0, False, False
    for i, ch in enumerate(cleaned):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start is not None:
                candidate = re.sub(r",(\s*[}\]])", r"\1", cleaned[start:i + 1])
                return json.loads(candidate)
    raise ValueError(f"no JSON object found in reply: {text[:200]!r}")


# Similes and comparisons, which are the loudest "a machine wrote this" tell in
# these stories. Measured, so the cap is a fact and not a taste: the reference
# videos in this niche run 0.13 comparisons per 100 words, the forge's own drafts
# ran 0.31, and the live pipeline's narrations run 0.07.
SIMILE_RE = re.compile(r"\b(like (?:a|an|the|some)\b|as if\b|as though\b|felt like\b"
                       r"|sounds like\b|looked like\b|kind of like\b|reminded me of\b)", re.I)
# Broad strokes that trade a real detail for a feeling.
HYPERBOLE = ("every single", "the whole community", "the entire restaurant", "never in my life",
             "completely destroyed", "ruined my life", "everyone stared", "the whole staff stared",
             "absolute silence", "dead silent", "pins drop")
# Second-person advice and moralising codas, which turn a story into a lecture.
# Advice and stated lessons. NOTE: a closing question TO THE VIEWER is deliberately
# NOT in this list — the mined card shows that is this niche's native closer
# ("Am I the jerk?", "What would you have done?"). It is the lesson the story
# "taught" that reads as a lecture, not the question.
ADVICE_SHAPES = ("remember:", "if you're ever", "if you are ever", "the lesson",
                 "let this be", "so if you", "moral of", "taught me that",
                 "taught me to", "taught me a", "schooled me",
                 "what i learned", "lesson i learned", "i learned that",
                 "i learned to", "the takeaway", "that's the thing about",
                 "looking back", "in hindsight")


# ---------------------------------------------------------------------------
# how the account lands
# ---------------------------------------------------------------------------
# The mined card measures this niche as ending on a question put to the viewer, and the
# narrator's account and the onlooker's account are now required to end on one. What must
# never happen again is the SAME question in every video, so every closing question is
# recorded in the ledger (see record_run) and a repeat of an earlier one is a violation.
# The villain's account is deliberately exempt: its last line is its admission.
#
# AND A SHAPE MAY LAND ON A STATEMENT INSTEAD. A shape that puts "ending_duty":
# "statement" in its block closes flat - its narrator does not ask the viewer for a
# verdict, because wanting the verdict is the one thing that character would never do -
# and then the duty runs the OTHER way: nothing asks for a question any more, and a
# question at the end becomes a violation the repair pass spends a call on. The duty is
# read from the shape dict (every caller that has one passes it), so a caller without one
# gets the house rule, which is every shape but `rant_confession_revenge`.
QUESTION_TAGS = ("origin", "bystander")

# What "ending_duty" may say. Anything else, or nothing at all, is the house rule.
ENDING_STATEMENT = "statement"

# The mined ending value is a measurement, not an instruction. Printed verbatim it would
# tell the villain's account to end on a question too, which contradicts the spine - so
# style_block() prints this governed version instead of the raw field.
GOVERNED_ENDING = (
    "- How stories end: the narrator's account and the onlooker's account close on ONE "
    "question put to the viewer, in that story's own words; the villain's account closes "
    "on its admission instead and never asks the viewer anything. Never a cliffhanger, a "
    "tease, a moral, or a \"to be continued\".")

# The same correction for a shape that lands flat, printed in place of the line above,
# because "close on ONE question" and "the close is a statement" cannot both be true in
# one prompt and the shape's ending is the one the story exists for.
GOVERNED_STATEMENT_ENDING = (
    "- How stories end for THIS shape: every account lands on a STATEMENT, in that "
    "story's own words. The narrator never asks the viewer for a verdict - asking for it "
    "would mean wanting it, and this narrator is not asking. No question mark in the last "
    "paragraph, no cliffhanger, a tease, a moral, or a \"to be continued\".")


def shape_ending_duty(arch: dict | None) -> str:
    """This shape's ending duty: "statement", or "question" for the house rule."""
    duty = str((arch or {}).get("ending_duty") or "").strip().lower()
    return ENDING_STATEMENT if duty == ENDING_STATEMENT else "question"


def closes_on_statement(arch: dict | None) -> bool:
    """Does every account of this family land on a statement, not a question?"""
    return shape_ending_duty(arch) == ENDING_STATEMENT


# A mined tense claim, in either direction. The card writes "present-tense" with a
# non-breaking hyphen (U+2011), so the separator is a class, not a plain "-".
_TENSE_RE = re.compile(r",?\s*(?:the\s+)?(?:present|past)[\s\u2010\u2011\u2012-]*tense\b[^.,;]*",
                       re.I)


def governed_title_pattern(card: dict) -> str:
    """The mined title pattern, minus the bracketed tag the pipeline writes itself.

    The niche's published titles do open with a bracketed tag ("[FULL STORY] ..."), and the
    miner measures that honestly - but on this channel that label is added by the publishing
    pipeline, so a title that already carries one would be labelled twice. Left ungoverned,
    the line actively invited the bug.
    """
    raw = str(card.get("title_pattern") or "")
    raw = re.sub(r",?\s*(?:often\s+)?opens with a short bracketed tag[^.;,]*", "", raw,
                 flags=re.I)
    raw = re.sub(r"\s{2,}", " ", raw).strip(" ,.;:-")
    if not raw:
        return ""
    return ("- Title pattern: %s. The bracketed label is added by the publishing pipeline, "
            "so the title itself never contains a bracket or a tag." % raw.rstrip("."))


def governed_pov_line(card: dict) -> str:
    """The mined point of view, with any tense claim removed.

    Re-mined on 19 Sep, the interpretive pass called this niche "first-person, present-tense
    narrative" while the transcripts are overwhelmingly past: 887 strong past markers
    ("was/were" 304, "said/told/knew" 476, "would/could/did" 107) against 98 present ones,
    with am/is/are appearing 15 times in 26,045 words. The house voice is past tense, so a
    mined claim about tense can only contradict it. The person and the direct address are
    kept, the tense is dropped, and VOICE states the tense on its own.
    """
    raw = _TENSE_RE.sub("", str(card.get("pov") or ""))
    raw = re.sub(r"\s{2,}", " ", raw).strip(" ,.;:-\u2010\u2011")
    if not raw:
        return ""
    return "- Point of view: %s." % raw.rstrip(".")


def governed_hooks_line(card: dict) -> str:
    """The mined hook number, explained instead of printed bare.

    The measurement added stock hook phrases to question marks in one total, and printed
    alone it read as "this many hooks" - which contradicted the two-micro-hook rule in
    VOICE. Measured over the mined transcripts, 136 of the 139 events were questions and a
    stock hook phrase appeared almost never, so the number governs QUESTIONS and the cap is
    untouched.
    """
    q = card.get("question_rate") or card.get("hook_density") or "the mined rate"
    line = ("- How often it hooks: the mined number counts QUESTIONS to the listener, not "
            "hook lines. Question rate: %s." % q)
    s = card.get("stock_hook_rate")
    if s:
        line += (" Stock hook phrases: %s, so the examples were not hooking every line." % s)
    return (line + " Treat it as a question rate, not licence to hook every line: the "
            "micro-hook rule stands unchanged at TWO written hook lines in the whole "
            "script. Questions are a different device and do not count against that cap - "
            "spread them through the story at about that rate, and never two sentences in "
            "a row.")


def _question_tagged(tag: str, arch: dict | None = None) -> bool:
    """Does this account have to land on a question put to the viewer?

    `arch` is the shape being written. A shape that lands on a statement (see
    ENDING_STATEMENT) tags nothing: the duty runs the other way and a question becomes
    the fault instead. Every caller that has a shape passes it - see closes_on_statement().
    """
    if closes_on_statement(arch):
        return False
    t = tag or ""
    return any(t.startswith(p) for p in QUESTION_TAGS)


def _norm_question(s: str) -> str:
    """Compare closing questions by their words, not their punctuation."""
    t = re.sub(r"[^a-z0-9\s]", " ", (s or "").lower())
    return re.sub(r"\s+", " ", t).strip()


def closing_question_stats(text: str) -> dict:
    """Does this account land on a question put to the viewer - and which question?"""
    sents = [s for s in split_sentences(text) if s.strip()]
    last = sents[-1].strip() if sents else ""
    t = last
    while t and t[-1] in "\"')\u201d\u2019\u00bb]}":
        t = t[:-1].rstrip()
    if not t.endswith("?"):
        return {"has_question": False, "question": "", "last_sentence": last}
    q = last.strip()
    if q and q[0] in "\"\u201c\u2018'":
        q = q[1:].strip()
    return {"has_question": True, "question": q, "last_sentence": last}


def stamp_questions(a: dict, used: list | None) -> dict:
    """Mark whether this closing question has already been spent in an earlier story.

    The ledger holds every question already used, so a worn one ("What would you have
    done?") cannot come back in the next video.
    """
    nq = _norm_question(a.get("closing_question"))
    prior = {_norm_question(x): x for x in (used or []) if str(x).strip()}
    a["closing_question_repeat"] = bool(nq) and nq in prior
    a["closing_question_repeat_of"] = prior.get(nq, "")
    return a


def question_penalty(a: dict) -> int:
    """Points for the accounts that must close on a question to the viewer."""
    n = 0
    if not a.get("has_closing_question"):
        n += 1
    if a.get("closing_question_repeat"):
        n += 1
    return n


# Sentence boundaries.
#
# The obvious split — r"(?<=[.!?])\s+" — misses every sentence that ends inside a closing
# quote, because the full stop is followed by \u201d and not by a space. In first-person
# stories that is a large share of the text: measured on one draft it merged
# '...to "adjust the ledger for budget reasons." I compared the forged memo' into a single
# 38-word "sentence". Every length metric was therefore inflated, and the rhythm pass kept
# trying to shorten run-ons that did not exist.
_SENT_CLOSERS = "\"'\u201d\u2019\u00bb)]}"
# A full stop after one of these is not a sentence end.
_ABBREV_RE = re.compile(r"\b(?:mr|mrs|ms|dr|prof|sr|jr|st|vs|etc|approx|fig|dept)\.$", re.I)


def split_sentences(text: str) -> list[str]:
    """Cut text into sentences, keeping a closing quote with the sentence it ends."""
    t = (text or "").strip()
    out: list[str] = []
    buf: list[str] = []
    i, n = 0, len(t)
    while i < n:
        ch = t[i]
        buf.append(ch)
        if ch in ".!?":
            j = i + 1
            while j < n and t[j] in _SENT_CLOSERS:
                buf.append(t[j])
                j += 1
            chunk = "".join(buf[-16:])
            if _ABBREV_RE.search(chunk) or re.search(r"\b[A-Za-z]\.$", chunk):
                i = j
                continue                      # "Ms." / an initial, not a boundary
            if j >= n or t[j].isspace():
                piece = "".join(buf).strip()
                if piece:
                    out.append(piece)
                buf = []
                i = j
                continue
        i += 1
    tail = "".join(buf).strip()
    if tail:
        out.append(tail)
    return out


# ---------------------------------------------------------------------------
# Mechanical prose scrub
# ---------------------------------------------------------------------------
# The model breaks punctuation at the character level in three ways that no
# word-level metric can see, because they are not word problems:
#
#   tangled quote runs  - it closes a quotation and then keeps closing it
#                         ("... captioned \u201cMorning vibes!\u201d\u201d\u201d\u201d.")
#   doubled terminators - a comma inside the quote plus a full stop after it
#                         ("... \u201cSofia's just sleepy,\u201d.")
#   a stray full stop   - a period where a list needed a comma, cutting one
#                         sentence into two ("... to Ethan. And Maya, they ...")
#
# The first two start inside a quotation, so they are a character fix and can be
# proved. The third cannot be fixed in general: measured across the 128 drafts on
# disk, 100 sentences legitimately open on And/But/Or ("And I learned that ..."),
# so a rule that rejoined every one of them would wreck them. Only the two
# boundary shapes that measured clean are rejoined:
#
#   S1  '. And <ProperName>,'        a compound object that lost its comma
#   S2  '. And <word> <word>, and '  a comma-list that lost its comma
#
# Both fired on real defects and on none of the legitimate openers across every
# draft on disk. Neither looks at a word: the shape of the list decides.
_QUOTE_RUN_RE = re.compile(r"[\u201d\"]{2,}")
# A comma or semicolon inside a quote, then a full stop: the full stop is the real
# sentence end, so the comma is the mark that has to go.
_COMMA_QUOTE_STOP_RE = re.compile(r"[,;](\s*[\u201d\u2019])\s*\.")
# A question or exclamation mark already ends the sentence, so the extra full stop
# is simply dropped.
_TERM_QUOTE_STOP_RE = re.compile(r"([!?])(\s*[\u201d\u2019])\s*\.")
_DOUBLE_STOP_RE = re.compile(r"\.\.(?=[^.]|$)")
_STRAY_NAMED_LIST_RE = re.compile(r"([a-z\u2019'])\. +And +([A-Z][a-z]+) *,")
_STRAY_COMMA_LIST_RE = re.compile(r"([a-z\u2019'])\. +And +([a-z]+ [a-z]+), +and +")


def _list_context(text: str, at: int, back: int = 160) -> bool:
    """Is this boundary inside a comma list? A comma before it says yes.

    The guard that keeps the comma-list rule off a legitimate sentence opener: an
    opener sits in its own sentence, with no comma behind it.
    """
    window = text[max(0, at - back):at]
    return "," in window.rsplit(".", 1)[-1]


def scrub_prose(text: str) -> tuple[str, dict]:
    """Fix the mechanical punctuation defects, deterministically.

    Called at the write boundary, so the text the audit measures and the text on
    disk are the same text. Returns the fixed text and a count per rule, so the
    run report can say what it repaired instead of hiding it.
    """
    t = text or ""
    counts = {"quote_runs": 0, "doubled_terminators": 0, "doubled_stops": 0,
              "stray_boundaries": 0, "total": 0}
    if not t.strip():
        return t, counts

    def _collapse(m: "re.Match") -> str:
        return "\u201d" if "\u201d" in m.group(0) else '"'

    t, n = _QUOTE_RUN_RE.subn(_collapse, t)
    counts["quote_runs"] = n
    t, n = _COMMA_QUOTE_STOP_RE.subn(r".\1", t)
    t, n2 = _TERM_QUOTE_STOP_RE.subn(r"\1\2", t)
    counts["doubled_terminators"] = n + n2
    t, n = _DOUBLE_STOP_RE.subn(".", t)
    counts["doubled_stops"] = n

    def _s2(m: "re.Match") -> str:
        if not _list_context(t, m.start()):
            return m.group(0)
        return "%s, and %s, and " % (m.group(1), m.group(2))

    t, n1 = _STRAY_NAMED_LIST_RE.subn(r"\1 and \2,", t)
    t, n2 = _STRAY_COMMA_LIST_RE.subn(_s2, t)
    counts["stray_boundaries"] = n1 + n2
    counts["total"] = sum(counts[k] for k in ("quote_runs", "doubled_terminators",
                                              "doubled_stops", "stray_boundaries"))
    return t, counts


def mech_defects(text: str) -> dict:
    """What is still mechanically wrong with a draft, as counts.

    The audit reports this so a residue the safe rules cannot touch is visible in
    the manifest rather than only in the prose. On a finished account it should be
    zero, because the scrub runs at the write boundary.
    """
    t = text or ""
    runs = len(_QUOTE_RUN_RE.findall(t))
    terms = (len(_COMMA_QUOTE_STOP_RE.findall(t))
             + len(_TERM_QUOTE_STOP_RE.findall(t)))
    stops = len(_DOUBLE_STOP_RE.findall(t))
    return {"quote_runs": runs, "doubled_terminators": terms,
            "doubled_stops": stops, "total": runs + terms + stops}


# A boundary the safe joiners above cannot take. Measured on every draft on disk:
# 117 sentences open on And/But/Or/So, and the fragment among them cannot be told
# from the legitimate openers by shape alone ("But I still walk those steps ...
# hearing the same whispers" is a real sentence). So the residue is COUNTED and
# handed to the repair brief as an edit, never rewritten here: a wrong text repair
# is baked into the story, while a wrong brief only asks the model to look.
_OPENER_RE = re.compile(r"^(?:And|But|Or|So|Yet)\b")
# An -ing participle taking an object, in the clause's verb slot - the shape of a
# clause that lost its finite verb ("flagging a $45,000 mismatch", "scrolling on
# his laptop").
_PARTICIPLE_OBJECT_RE = re.compile(
    r"\b\w{5,}ing\s+(?:a|an|the|his|her|their|its|our|my|your|this|that|these|those|"
    r"every|each|some|any|no|another|on|at|into|over|to|for|with|about|through|"
    r"across|past|down|up)\b", re.I)
# Anything that can carry a tense. If one is present the clause has a verb, so it
# is a sentence and not a fragment. The -s list is the risky part, so it is kept
# evidence-based: every word on it was found in a legitimate opener across the 131
# drafts, and none of them is ever a finite verb.
_TENSE_AUX = frozenset("""am is are was were be been being do does did has have had
can could will would shall should may might must""".split())
_TENSE_CONTRACTION = frozenset("""couldn't didn't wasn't isn't don't doesn't hasn't
hadn't wouldn't shouldn't can't won't aren't weren't i'm i've i'd we're we've they're
you're it's that's there's he's she's what's who's let's""".split())
_TENSE_IRREGULAR = frozenset("""went came took made saw told left kept wrote gave began
ran fell slid broke brought bought found got said had spent sent held put set let met
paid read sat sang sold stood thought understood woke won wore knew threw grew drew
flew blew chose drove ate drank felt fought forgot hung heard hid hit hurt laid led
lent lit lost meant rode rose shook shot showed shut slept spoke stole stuck swam swore
swept taught tore dug froze rang arose became bent bet bit bled bound built burst cast
caught clung crept dealt fed fled flung forbade knelt leapt learnt sought shed shone
shrank sank slung spun spat split spread sprang stung strode struck swung threw thrust
trod undertook upset wove wept wound withdrew""".split())
# -s words that are never a finite verb.
_TENSE_S_NEVER = frozenset("""his this as its us yes always perhaps sometimes yours
hers theirs ours status basis analysis business process focus access towards across
unless thus plus those these was is has does anyway""".split())


def _tense_bearing(sentence: str) -> bool:
    """Can anything in this sentence carry a tense? If so it is not a fragment."""
    for w in re.findall(r"[A-Za-z][A-Za-z'\u2019-]*", sentence):
        low = w.lower().replace("\u2019", "'").strip("'")
        if low in _TENSE_AUX or low in _TENSE_CONTRACTION or low in _TENSE_IRREGULAR:
            return True
        if len(low) > 4 and low.endswith("ed"):
            return True
        if low.endswith("s") and not low.endswith("ss") and low not in _TENSE_S_NEVER:
            return True
    return False


def stray_opener_stats(text: str) -> dict:
    """Sentences that are not sentences: a fragment hanging off the line before.

    A full stop has cut a sentence in half and the piece after it has no verb of
    its own. The safe joiners cannot take it (see the note above _OPENER_RE), so
    this measures it and, for the brief, returns each boundary together with the
    sentence it belongs to, so the model can see the join it has to make.
    """
    sentences = split_sentences(text)
    examples: list[str] = []
    for i, s in enumerate(sentences):
        if not _OPENER_RE.match(s):
            continue
        if not _PARTICIPLE_OBJECT_RE.search(s):
            continue
        if _tense_bearing(s):
            continue
        prev = " ".join((sentences[i - 1] if i else "").split()[-9:])
        examples.append(("%s %s" % (prev, s)).strip()[:200])
    return {"stray_openers": len(examples), "stray_opener_examples": examples}


# Words too common to signal a repeated fact. Kept deliberately small: the check
# is about content words, and an over-long stop list would hide real repetition.
_FLOW_STOP = set("""the and but because while which that this these those with from into
about after again against before being below between both during further having other
over same some such than their theirs them themselves then there these they this those
through under until very were what when where which while whom would your yours yourself
i me my mine we us our you your he him his she her hers it its they them there here then
was were been being have has had will would can could should may might must just really
very much more most only also""".split())

_QUOTE_RE = re.compile(r"[\"\u201c\u201d]")

# A sentence that only reports a feeling, and reports nothing checkable. The
# momentum rule bans these ("I read the email twice" beats "I was stunned"), and
# they are invisible to the restatement check because a feeling has no content
# words worth repeating.
# Spelled-out quantities ("nineteen", "eleven years", "sixty"). Used ONLY to stop
# the reaction detector misfiring on a concrete sentence: "I was nineteen, working
# nights at the corner coffee shop" is a setting, not a feeling. Not used for
# anchored_pct, where counting an idiomatic "one of them" would inflate the score.
_NUMWORD_RE = re.compile(
    r"\b(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|"
    r"fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|"
    r"sixty|seventy|eighty|ninety|hundred|thousand|million)\b", re.I)

_REACTION_RE = re.compile(
    r"^\s*(i|we)\s+(felt|feel|was|were|knew|know|realized|realised|wondered|wonder|"
    r"couldn'?t believe|could not believe|stood there|sat there|watched|stared)\b", re.I)


def _mid_sentence_name(sentence: str) -> bool:
    """A capitalised word after the first position is a name, not just a capital."""
    for i, tok in enumerate(sentence.split()):
        if i == 0:
            continue
        if re.match(r"[A-Z][a-z]{2,}", tok.strip("\u201c\u201d\"\'(),.!?;:")):
            return True
    return False


def flow_stats(text: str) -> dict:
    """Deterministic check for the momentum rule.

    The failure mode it guards is a sentence that restates something the viewer
    already has, or one that carries no concrete anchor at all. Both are counted
    here, locally, so a model's own opinion of its draft cannot hide them. The
    reference narration is dense with numbers, dates, prices and spoken lines,
    which is what makes it sound like evidence rather than commentary.
    """
    sentences = split_sentences(text)
    seen: set = set()
    restated: list = []
    reactions: list = []
    anchored = 0
    for s in sentences:
        cw = {w for w in re.findall(r"[a-z']{4,}", s.lower()) if w not in _FLOW_STOP}
        if not cw:
            continue
        if seen and len(cw & seen) / len(cw) >= 0.8:
            restated.append(s)
        seen |= cw
        has_anchor = bool(_NUMBER_RE.search(s) or _QUOTE_RE.search(s)
                          or _mid_sentence_name(s))
        if has_anchor:
            anchored += 1
        elif _REACTION_RE.match(s) and not _NUMWORD_RE.search(s):
            reactions.append(s)
    n = len(sentences)
    return {
        "sentences": n,
        "restated_sentences": len(restated),
        "restated_pct": round(len(restated) / n * 100, 1) if n else 0.0,
        "restated_examples": restated[:3],
        "anchored_sentences": anchored,
        "anchored_pct": round(anchored / n * 100, 1) if n else 0.0,
        "reaction_only_sentences": len(reactions),
        "reaction_only_examples": reactions[:3],
    }


# ---------------------------------------------------------------------------
# filler: sentences that add words without anything happening
# ---------------------------------------------------------------------------
# WHY THIS EXISTS. A short account is lengthened by asking the model to add words,
# and the cheapest answer is to describe the room instead of the story: "The
# microphone crackled." "The hall's clock ticked louder." Measured on the first
# finished family (2026-10-23): its offender account was extended 474 -> 724 words
# by the length guard and eleven of the sentences it gained contain no person, no
# number, no quote and no name - 12.6% of the account - against 0% in the narrator's
# account, which was never padded. Every word was inside the contract. The story
# was still not there, and no check could see it.
#
# The test is deliberately narrow, because a false positive here tells the writer to
# delete a real beat. A sentence is filler only when ALL of these hold:
#   * no person is on the page - no I/we/you/he/she/they/it, no person noun;
#   * nothing checkable is in it - no number, no quoted line;
#   * no name is in it - no capitalised word except its own first;
#   * what happens in it is ambience - a sound, a light, a smell or a state
#     changing. "The speaker hit the floor" has nobody in it either, and it is the
#     event the account exists for, so it survives: impact is not ambience.
FILLER_MAX_PCT = 6.0        # share of an account's words before the gate blocks it
FILLER_NEW_WORDS_MAX = 12   # words a lengthening rewrite may ADD as pure room

_FILLER_PERSON = frozenset("""i me my mine myself we us our ours ourselves you your
yours yourself he him his himself she her hers herself they them their theirs
themselves it its itself""".split())
_FILLER_PERSON_NOUN = frozenset("""waiter waitress manager guest guests aunt uncle
mother father mom dad brother sister cousin grandmother grandfather grandma grandpa
nephew niece husband wife son daughter friend neighbour neighbor boss priest officiant
photographer caterer bartender stranger groom bride family relatives colleagues
coworker""".split())
# What room does instead of people: it hums, ticks, flickers and settles. This is a
# denylist on purpose. An allowlist of "real events" was tried first and it called
# "The seal arrived." filler, because arrival is not a word anyone thinks to list.
# A sentence has to DO one of these to be scenery; anything else is left alone, so
# the rule misses some padding and never invents it.
_AMBIENCE_VERB = frozenset("""crackled crackle crackles ticked tick ticks hummed hum
buzzed buzz creaked creak groaned groan whined beeped chirped rattled hissed dripped
rustled flickered flicker glowed shimmered echoed echo sounded sound murmured
murmur murmurs mingled mingle lingered linger settled settle dimmed dim grew grow
grown faded fade wafted smelled smelt drifted drift hung""".split())
_FILLER_QUOTE_RE = re.compile(r"[\"\u201c]")
_FILLER_START_WORDS = frozenset("""the a an it this that there then but and so after
before when while every two three one no nobody nothing someone his her their our my
some half most both all each another any""".split())


def _word_base(token: str) -> str:
    """The word a contraction starts with: I'd -> i, it's -> it."""
    return token.lower().replace("\u2019", "'").split("'")[0]


def filler_sentence(sentence: str) -> bool:
    """Is this sentence room, with nobody in it and nothing happening?"""
    s = (sentence or "").strip()
    if not s or s[:1].islower():
        # A fragment the splitter cut out of a quoted line is not a sentence to
        # judge; stray_opener_stats() already reports those.
        return False
    tokens = re.findall(r"[A-Za-z][A-Za-z'\u2019\-]*", s)
    if not tokens:
        return False
    low = [t.lower() for t in tokens]
    if any(_word_base(t) in _FILLER_PERSON for t in low):
        return False
    if any(t in _FILLER_PERSON_NOUN for t in low):
        return False
    if _NUMBER_RE.search(s) or _FILLER_QUOTE_RE.search(s):
        return False
    if not any(t in _AMBIENCE_VERB for t in low):
        return False
    # A capitalised word anywhere past the first is a name.
    if any(re.match(r"^[A-Z]", t) for t in tokens[1:]):
        return False
    first = tokens[0]
    if (re.match(r"^[A-Z][a-z]{2,}", first)
            and first.lower() not in _FILLER_START_WORDS):
        return False
    return True


def filler_stats(text: str) -> dict:
    """How much of an account is room rather than story, counted not felt."""
    sentences = [s for s in split_sentences(text or "") if s.strip()]
    words = len((text or "").split())
    found = [s.strip() for s in sentences if filler_sentence(s)]
    fw = sum(len(s.split()) for s in found)
    return {"filler_sentences": len(found), "filler_words": fw,
            "filler_pct": round(fw / words * 100, 1) if words else 0.0,
            "filler_examples": found[:5]}


def filler_added(before: str, after: str) -> dict:
    """The room a rewrite ADDED. Padding that was already there is not its fault.

    This is the half that matters for the length guard: "add two hundred words" is
    answered with scenery when nobody says what the added words have to contain, so
    the rewrite is judged on the filler that is NEW in it rather than on the total.
    """
    def key(s: str) -> str:
        return " ".join(re.findall(r"[a-z0-9$']+", s.lower()))

    seen = {key(s) for s in split_sentences(before or "") if s.strip()}
    added = [s.strip() for s in split_sentences(after or "")
             if s.strip() and key(s) not in seen and filler_sentence(s)]
    return {"sentences": added[:5], "count": len(added),
            "words": sum(len(s.split()) for s in added)}


def commentary_added(before: str, after: str) -> dict:
    """The opinion a rewrite ADDED. An account already over the ceiling is not its fault.

    Same argument as filler_added(), for the half filler_stats() cannot see. A repair
    inherits an account that may already be 20% opinion - measured on the family in
    forge_samples on 2026-10-23 - and "rewrite ONLY the flagged sentences" cannot get
    that under 15% without rewriting sentences the brief told the model to leave alone.
    The first live repair was refused twice for exactly that: the gate was stricter
    than its own brief, so no rewrite the brief asked for could ever pass.

    So the rewrite is judged on the opinion IT wrote. The total is still measured,
    reported next to the repair, and publish_blockers() still refuses the story until
    the account is under the ceiling - by the pass whose job that is.
    """
    def key(s: str) -> str:
        return " ".join(re.findall(r"[a-z0-9$']+", s.lower()))

    seen = {key(s) for s in split_sentences(before or "") if s.strip()}
    added = [s.strip() for s in split_sentences(after or "")
             if s.strip() and key(s) not in seen and commentary_sentence(s)]
    return {"sentences": added[:5], "count": len(added),
            "words": sum(len(s.split()) for s in added)}


def measure_filler(texts: dict, accounts=("origin",)) -> dict:
    """Every shipped account against the filler ceiling, from its own text."""
    out: dict = {"accounts": {}, "ok": True, "missed": [], "limit_pct": FILLER_MAX_PCT}
    for acct in accounts:
        body = (texts.get(acct) or "").strip()
        if not body:
            continue
        f = filler_stats(body)
        out["accounts"][acct] = {"filler_words": f["filler_words"],
                                 "filler_sentences": f["filler_sentences"],
                                 "pct": f["filler_pct"],
                                 "examples": f["filler_examples"],
                                 "ok": f["filler_pct"] <= FILLER_MAX_PCT}
    out["missed"] = [a for a, v in out["accounts"].items() if not v["ok"]]
    out["ok"] = not out["missed"]
    return out


# ---------------------------------------------------------------------------
# commentary: sentences that report an opinion instead of an event
# ---------------------------------------------------------------------------
# WHY THIS EXISTS. filler_stats() only sees sentences with nobody in them, so a model
# that pads can step around it by naming itself: "I thought I was protecting the event
# from awkward silence." Nobody is missing, nothing checkable is in it, and the sentence
# still moves nothing. On the rebuilt family (2026-10-23) every sentence carried an
# "I", so it scored 0.0% filler while eight of its 65 sentences were exactly this.
#
# The test: a first-person sentence, at least COMMENTARY_MIN_WORDS long (the five-word
# punch "I was wrong about that." is the good kind and is exempt), with no number, no
# quoted line and no name in it, whose verb is thinking or feeling rather than doing.
# Measured over the 90 accounts on disk before the ceiling was chosen: median 4.8%,
# p90 18.8%, max 39.5%, and 11 of the 90 sit above 15%. The ceiling is 15% - one
# sentence in seven - so it names the accounts that lean on commentary rather than the
# ones that use it for a beat. The first family under it reads 4.0% / 20.0%.
COMMENTARY_MAX_PCT = 15.0
COMMENTARY_MIN_WORDS = 6

_COMMENTARY_VERB = frozenset("""thought think knew know felt feel believed believe
assumed assume wanted want hoped hope realised realized reminded meant expect expected
figured guessed wondered decide decided tried seemed""".split())

_COMMENTARY_FIRST = re.compile(r"^\s*(?:i|we)\b", re.I)
# "I" is capitalised in the middle of a sentence too, so the first-person pronouns
# are exempt from the name test - otherwise "I thought I was..." reads as a name.
_COMMENTARY_SELF = frozenset("i we my me our".split())


def commentary_sentence(sentence: str) -> bool:
    """A first-person opinion with nothing checkable in it."""
    s = (sentence or "").strip()
    if len(s.split()) < COMMENTARY_MIN_WORDS:
        return False
    if not _COMMENTARY_FIRST.match(s):
        return False
    if _NUMBER_RE.search(s) or _QUOTE_RE.search(s):
        return False                       # a number or a spoken line is evidence
    tokens = re.findall(r"[A-Za-z][A-Za-z'’\-]*", s)
    if any(re.match(r"^[A-Z]", t) and t.lower() not in _COMMENTARY_SELF
           for t in tokens[1:]):
        return False                       # a name is a fact
    return any(t.lower() in _COMMENTARY_VERB for t in tokens)


def commentary_stats(text: str) -> dict:
    """How much of an account is the narrator thinking out loud, counted not felt."""
    sentences = [s for s in split_sentences(text or "") if s.strip()]
    found = [s.strip() for s in sentences if commentary_sentence(s)]
    return {"commentary_sentences": len(found),
            "commentary_pct": round(len(found) / len(sentences) * 100, 1)
            if sentences else 0.0,
            "commentary_examples": found[:5]}


def measure_commentary(texts: dict, accounts=("origin",)) -> dict:
    """Every shipped account against the commentary ceiling, from its own text."""
    out: dict = {"accounts": {}, "ok": True, "missed": [],
                 "limit_pct": COMMENTARY_MAX_PCT}
    for acct in accounts:
        body = (texts.get(acct) or "").strip()
        if not body:
            continue
        c = commentary_stats(body)
        out["accounts"][acct] = {"sentences": c["commentary_sentences"],
                                 "pct": c["commentary_pct"],
                                 "examples": c["commentary_examples"],
                                 "ok": c["commentary_pct"] <= COMMENTARY_MAX_PCT}
    out["missed"] = [a for a, v in out["accounts"].items() if not v["ok"]]
    out["ok"] = not out["missed"]
    return out


def publish_blockers(manifest: dict) -> list:
    """The measured verdicts that outrank the critic, in a fixed order.

    `publishable` used to be whatever the model critic said, plus three local checks.
    A failing TITLE was measured and then ignored - the first family shipped a
    blocker list of [] next to `titles.audit.villain.ok: false`. Everything that has
    been measured belongs here, so the flag cannot disagree with the report above it.
    """
    blockers: list = []
    if (manifest.get("family_overlap") or {}).get("ok") is False:
        blockers.append("family_overlap")
    _lc = manifest.get("length_contract") or {}
    if _lc.get("accounts") and not _lc.get("ok"):
        blockers.append("length_contract")
    _fl = manifest.get("filler") or {}
    if _fl.get("accounts") and not _fl.get("ok"):
        blockers.append("filler")
    _co = manifest.get("commentary") or {}
    if _co.get("accounts") and not _co.get("ok"):
        blockers.append("commentary")
    _ct = manifest.get("continuity") or {}
    if _ct.get("accounts") and not _ct.get("ok"):
        blockers.append("continuity")
    _ta = (manifest.get("titles") or {}).get("audit") or {}
    if _ta and _ta.get("ok") is False:
        blockers.append("titles")
    return blockers


# ---------------------------------------------------------------------------
# remorse (villain POV only)
# ---------------------------------------------------------------------------
# The failure this guards: a villain account that states a wrong and retracts it in the
# same breath. Measured on the first family written under the old prompt, 60 sentences
# produced 1 clean admission and 12 that excused it, and every guilt beat was cancelled
# by a "but" inside its own sentence:
#   "I felt a flicker of guilt, but I also felt the weight of my own expectations."
# A model's opinion of its own draft cannot see that, so it is counted here instead.
#
# Only the villain account is scored. The origin narrator is the victim and the
# bystander is not the one who did it, so demanding an admission from either would be
# wrong - which is why every caller passes a tag and only "villain" adds these.
# What counts as a sentence where the villain OWNS the act.
#
# The 43 phrasings below only recognise a confession worded the way a remorseful
# narrator words one. Measured on 43 villain accounts, 20 contain no such sentence
# while opening the way the prompt tells them to - by naming the act in their own
# words ("I flooded the bathroom on purpose", "I siphoned water from the main line").
# Both were scored as owning nothing, and each then paid a repair call to have its
# admission reworded into confessional vocabulary it was never asked to use.
#
# The second signal is grounded in the family's own account of the wrong. It is a
# conjunction of guards plus a content-word overlap, because overlap alone is not
# evidence: at a lower threshold it fired on "I called the senior partner" and
# "I walked away from the conference room, coffee cup in hand".
_ACT_SUBJECT_FIRST = re.compile(r"^(i|i'?d|i'?ve|i'?m|i'?ll)\b", re.I)
# A copula says what someone WAS, not what they did: "I was 31 when the lease talks
# hit". Every opening-window false positive the probe produced began with one.
_ACT_STATE_START = re.compile(
    r"^(i (was|were|am)|i'?m|"
    r"i'?d (always |never |also |still |only |just )?been|"
    r"i (had|have) (always |never |also |still |only |just )?been|"
    r"i still|i keep|i kept|i own|i owned|i held|i hold|i had)\b", re.I)
# A REACTION is not an act. The gerunds are load-bearing: without them, "I walked
# away from the conference room, coffee cup in hand, feeling the weight of the room
# shift" scored as a CLOSING admission - one defence silently passed. Missing a true
# positive is the safe direction here; a false one is not.
_ACT_OBSERVING = re.compile(
    r"\b(saw|see|seen|seeing|heard|hear|hearing|noticed|notice|noticing|watched|"
    r"watch|watching|felt|feel|feeling|thought|think|thinking|knew|know|knowing|"
    r"wondered|wonder|wondering|realised|realized|realising|realizing|understood|"
    r"decided|remember|remembered|remembering|looked|glanced|stared|seemed|"
    r"appeared|smelled|smelt|learned|learnt|figured|guessed|hoped|hoping|wanted|"
    r"wished|assumed|fear|feared|expect|expected|tried|trying|read|reading)\b",
    re.I)
# Possession and role stasis are states of having, not acts: "I still have my shell
# company", "I keep the policy document on my desk", "I got a formal statement".
_ACT_POSSESSION = re.compile(
    r"\b(had|have|has|kept|keep|own|owned|held|hold|got|gotten|received|"
    r"still have|still had|was the one who|am the one who)\b", re.I)
# An intent marker makes the act deliberate, which is what an admission of a wrong
# sounds like when it is not phrased as a confession. It still needs ONE shared word
# with the family's wrong, so it cannot rescue a sentence about nothing.
_ACT_INTENT = re.compile(
    r"\b(on purpose|deliberately|deliberate|intentionally|by design|"
    r"i (decided|chose|chosen|set out|planned|meant|made sure) to|"
    r"it was me|i did it|i was the one who)\b", re.I)
_ACT_NEGATED_PRED = re.compile(
    r"^(i (didn'?t|did not|never|don'?t|do not|wouldn'?t|would not|"
    r"can'?t|cannot|couldn'?t|could not|won'?t|will not|hadn'?t|had not|"
    r"wasn'?t|was not|weren'?t|were not|haven'?t|have not)\b)", re.I)
# The model emits typographic punctuation, and every "'?t" pattern in this
# file is blind to it: the apostrophe in "I didn’t know she had an HR email" is
# U+2019 rather than ASCII, so that deliberate entry never fired at all. Quotes
# are folded too, so a reporting frame is recognisable without a \u escape
# inside a pattern.
_PLAIN_PUNCT = str.maketrans({"’": "'", "‘": "'", "ʼ": "'",
                              "“": '"', "”": '"'})
_ACT_STOP = frozenset("""
the and that with was were for you your they them their this these those have has had
into out over from been being will would could should about after before because while
when what which where there here then than just only also very much more most some any
all his her its own him she he it is are not but did does doing done said says say told
every each other another same again still even ever never back away really actually
since until during against between without within upon around through
asked ask keep kept off onto come came gets get getting
polite politely thing things something anything everything nothing someone somebody
day days week weeks month months year years time times morning mornings night nights
first second third one two three four five six seven eight nine ten new old
""".split())
# The overlap threshold. Measured on all 43 accounts: at 2 the signal fired on
# ordinary narrative that shares a word with the wrong; at 3, 90 sentences flagged
# across 43 accounts and every one was read. The intent path needs only one shared
# word, because "on purpose" is itself the claim of ownership.
ACT_MIN_OVERLAP = 3
# Which bible fields describe the WRONG. Read narrowly (the_injustice / villains_secret
# / escalation_ladder), the flood family is invisible: its draft opens and closes on
# "I flooded the bathroom on purpose" while the word "flood" appears only in
# premise_summary, family_title, evidence, vindication, anchors and series_hooks.
ACT_FIELDS = ("the_injustice", "villains_secret", "escalation_ladder",
              "premise_summary", "family_title", "evidence", "powerlessness_beat",
              "backstory")


def _act_stem(w: str) -> str:
    w = w.lower().strip("'-")
    for suf in ("ing", "edly", "ed", "es", "s"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def _act_content(text: str) -> set:
    low = (text or "").lower().translate(_PLAIN_PUNCT)
    out = set()
    for w in re.findall(r"[a-z][a-z'\-]+", low):
        if len(w) < 4 or w in _ACT_STOP:
            continue
        out.add(_act_stem(w))
    return out


def villain_act_vocab(bible: dict | None) -> frozenset:
    """The family's own words for what the villain did. Empty when there is no bible,
    which makes every act check below a no-op on an untagged draft."""
    out: set = set()
    for k in ACT_FIELDS:
        stack = [(bible or {}).get(k)]
        while stack:
            x = stack.pop()
            if isinstance(x, str):
                out |= _act_content(x)
            elif isinstance(x, list):
                stack.extend(x)
            elif isinstance(x, dict):
                stack.extend(x.values())
    return frozenset(out)


def act_admission_indices(sentences: list, vocab) -> list:
    """Sentences in which the villain, as the doer, states the family's own wrong."""
    if not vocab:
        return []
    hits = []
    for i, s in enumerate(sentences):
        # Curly quotes defeat every "'?t" guard below, and a curly apostrophe is what
        # the writer actually emits.
        body = s.strip().translate(_PLAIN_PUNCT).lstrip("\"'")
        if not _ACT_SUBJECT_FIRST.match(body):
            continue
        if _ACT_STATE_START.match(body) or _ACT_NEGATED_PRED.match(body):
            continue
        if body.endswith("?"):
            continue
        if _ACT_OBSERVING.search(body) or _ACT_POSSESSION.search(body):
            continue
        if any(re.search(p, body, re.I) for p in _DENY_PATTERNS):
            continue
        if _is_excuse_sentence(body):
            continue
        ov = len(_act_content(body) & vocab)
        if ov >= ACT_MIN_OVERLAP or (ov >= 1 and _ACT_INTENT.search(body)):
            hits.append(i)
    return hits


_ADMIT_PATTERNS = (
    r"\bi was wrong\b", r"\bthat was (unfair|cruel|wrong|selfish)\b",
    r"\bi knew (it|that) was wrong\b", r"\bi knew better\b",
    r"\bi admit(ted)?\b", r"\bi (shouldn'?t|should not) have\b",
    r"\bmy fault\b", r"\bi apolog", r"\bi'?m sorry\b", r"\bi am sorry\b",
    r"\bi regret\b", r"\bi hurt (her|him|them|you)\b",
    r"\bi cost (her|him|them)\b", r"\bi took from\b", r"\bi used (her|him|them)\b",
    r"\bi lied\b", r"\bi stole\b", r"\bi let it happen\b",
    r"\bi handled it badly\b", r"\bi was cruel\b", r"\bi was the reason\b",
    r"\bi failed (her|him|them)\b", r"\bi owe\b",
    # Remorse beats. Cancelled in place they are the defect; standing alone they count.
    r"\bi felt (a flicker of |a pang of )?guilt\b", r"\b(i felt|i was) ashamed\b",
    r"\bi couldn'?t (look|face) (her|him|them)\b",
    # Plain statements of the act. Measured on a 20b family that DID confess - "I
    # didn't just let Lena miss a shift. I let her miss a shift because I needed a
    # break." - but was scored as owning nothing, because none of the phrasings above
    # matched how a model actually words a confession.
    r"\bi let (her|him|them) (down|miss|pay|take|carry|cover)\b",
    r"\bi didn'?t just\b", r"\bi did it because\b",
    r"\bi(’|')?m the one who\b", r"\bi was the one who\b",
    r"\bi took (her|his|their) (money|shift|credit|spot|place|turn)\b",
    # Phrasings a model actually reaches for. Measured on a 120b family that opened
    # "I stole the credit for the volunteer rota" and "I knew I was crossing a line",
    # and was scored as owning nothing, because none of the patterns above matched how
    # it worded the confession.
    r"\bcross(ed|ing)? a line\b",
    r"\bi was wrong to\b", r"\bi betrayed\b", r"\bi cheated\b",
    r"\bi made a (mistake|choice)\b", r"\bi was (greedy|selfish|cowardly)\b",
    r"\bi should have\b", r"\bwhat i did\b", r"\bi took (the )?credit\b",
    # Measured on a 20b family that wrote "I did it." on its own and "I am the one
    # who kept the partnership alive", and scored as owning nothing.
    r"\bi did it\b", r"\bi am the one who\b",
)
# Saying you feel nothing is not a confession - it is the failure this whole section
# exists to catch. Counted separately because it is unambiguous, unlike a ratio.
_DENY_PATTERNS = (
    r"\bi didn'?t feel (guilty|bad|anything|ashamed)\b",
    r"\bi don'?t feel guilt\w*\b", r"\bi felt no guilt\b", r"\bi feel no guilt\b",
    r"\bi didn'?t regret\b", r"\bi don'?t regret\b", r"\bno guilt\b",
    r"\bi'?d do it again\b", r"\bi would do it again\b", r"\bnot sorry\b",
    r"\bi wasn'?t sorry\b",
)
_JUSTIFY_PATTERNS = (
    r"\bi told myself\b", r"\bi tell myself\b", r"\bi had to\b", r"\bi needed to\b",
    r"\bi only wanted\b", r"\bjust wanted\b", r"\bi was trying to\b",
    r"\bi didn'?t mean\b", r"\bi never meant\b", r"\bi didn'?t know\b",
    r"\bi had no choice\b", r"\banyone would have\b", r"\bthey made me\b",
    r"\bown good\b", r"\bi was protecting\b", r"\bi deserved\b",
    r"\bi felt relief\b", r"\bi liked how\b", r"\bi keep\b", r"\bi still\b",
    r"\bi protect\b",
    r"\bi didn'?t think\b", r"\bit was a shortcut\b", r"\bmy justification\b",
    r"\bit was necessary\b", r"\bnon-?negotiable\b",
    r"\bmy (bonus|paycheck|metrics|performance|numbers)\b",
    r"\bthe project needed\b", r"\bi saw an opportunity\b",
    r"\bi chose to (ignore|delay|hide|skip|keep|wait)\b",
    r"\bi wasn'?t (the one|trying)\b",
)


# The justify bucket as MOVES rather than wording. It is the second excuse bucket:
# what a defensive person says that is not one of the five named registers. Every
# frame below corresponds to an entry the phrase list already tried to make, so this
# cannot widen the bar - it can only stop the bar being measured in the wrong place.
_JUSTIFY_FRAMES = (
    # I wanted it, and that is why - the self-interest move
    ("self_interest", (
        (r"\b(i|we) (only|just|really) wanted\b",),
        # The money is the REASON, not the outcome. "my" only, and a reason cue: with
        # "the" and no cue this fired on "Luca signed because he trusted the numbers"
        # and on "My next contract paid me $95,000 a year ... and I kept my bonus."
        (r"\bmy (bonus|paycheck|salary|wage|metrics|performance|numbers|commission)\b",
         r"\b(would have|because|\bso\b|on the line|at risk|at stake|"
         # "depended on" / "hinged on" name the reason without a conjunction:
         # "And my bonus depended on that metric." Measured on all 43 accounts,
         # the dependence cue adds that sentence and nothing else. The ambiguous
         # "turned on" is deliberately left out.
         r"\b(depend\w*|hinged|rested|rode|hung) on\b|"
         r"to (keep|save|hold|pay|cover|avoid|protect))\b"),
        (r"\bi saw an opportunity\b",),
        (r"\b(i|we) chose to (ignore|delay|hide|skip|keep|wait)\b",),
        (r"\bfor my own good\b",),
        # Only the money: "for the house" fired on "I heard the joke about how I had
        # paid for the house for seven years", which is history, not self-interest.
        (r"\bfor the (numbers|quarter|bonus)\b",),
    )),
    # It had to be done / I was made to
    ("necessity", (
        (r"\bi (had|needed) to\b",),
        (r"\bi had no (choice|option)\b",),
        (r"\bit was necessary\b",),
        (r"\bnon-?negotiable\b",),
        # "I did what was necessary" and "I still think X needed ..." are the
        # same move worded by the model. The reason word is fused with "I still
        # think" so a bare "necessary" or "needed" cannot count setting.
        (r"\bi still think\b", r"\bnecessar"),
        (r"\bi still think\b", r"\bneeded\b"),
        # Parity with the phrase list: only "the project needed". The wider version
        # fired on "The system needed a single point of control", which is setting.
        (r"\bthe (project|job) needed\b",),
        (r"\b(they|he|she) made me\b",),
        (r"\bown good\b",),
    )),
    # I told myself / my justification
    ("self_talk", (
        (r"\bi (told|tell) myself\b",),
        (r"\bmy justification\b",),
        (r"\bi (was|am) protecting\b",),
        (r"\bi protect\b",),
    )),
    # It was nothing, really
    ("minimisation", (
        (r"\bit was a shortcut\b",),
        (r"\bi (didn'?t|never) think\b",),
        (r"\b(not|wasn'?t|isn'?t) a big deal\b",),
    )),
    # I never meant to
    ("no_intent", (
        (r"\bi (didn'?t|never) (mean|meant)\b",),
        (r"\b(i|it) (didn'?t|never) (intend|intended)\b",),
    )),
    # I didn't know / I wasn't the one
    ("no_knowledge", (
        (r"\bi didn'?t know\b",),
        (r"\bi wasn'?t (the one|trying)\b",),
        (r"\banyone would have\b",),
    )),
    # It did not touch me. "I didn't feel guilty" is deliberately absent: that is a
    # guilt denial, counted on its own by _DENY_PATTERNS, and counting it in both
    # places would charge one sentence twice.
    ("relief", (
        (r"\bi felt relief\b",),
    )),
)
_JUSTIFY_FRAME_RES = tuple(
    (name, tuple(tuple(re.compile(p, re.I) for p in frame) for frame in frames))
    for name, frames in _JUSTIFY_FRAMES)

# Someone else's excuse is not this account's excuse. The flat list counted
# "He said, 'I didn't know Luis was doing this.'" because its pattern lives inside the
# quotation marks. A report whose subject is the speaker ("I said, ...") is
# deliberately NOT caught - that is the villain in their own words.
_JUSTIFY_REPORTING = (
    re.compile(r"\b(he|she|they|it|we|everyone|the [a-z]+|[A-Z][a-z]+)\s+\S{0,14}\s?"
               r"(said|says|asked|replied|told|tells|texted|wrote|whispered|shouted|"
               r"posted|added|insisted|admitted|muttered|snapped|laughed)\b", re.I),
    re.compile(r'\b(he|she|they)\b[^"]{0,30}"', re.I),
)


def justify_sentence(s: str) -> list:
    """The excuse moves in this sentence, judged by meaning. Empty means none.

    Questions are skipped for the same reason the registers skip them: the mandated
    closing question is put to the VIEWER, and the flat list counted it as a
    justification.
    """
    body = (s or "").strip().translate(_PLAIN_PUNCT)
    if body.endswith("?"):
        return []
    if any(p.search(body) for p in _JUSTIFY_REPORTING):
        return []
    for name, frames in _JUSTIFY_FRAME_RES:
        for frame in frames:
            if all(p.search(body) for p in frame):
                return [name]
    return []
# A sentence that admits something and then takes it back with a conjunction has not
# admitted anything. "but" is the one that matters; the rest are the same move.
_ERASER_RE = re.compile(r"\b(but|though|although|yet|still|anyway|only)\b", re.I)

# The registers a defensive person actually excuses themselves in. Counted, not
# generated: the writer is told the register and must build its own sentence, because
# an example quoted into a prompt earlier in this project came back verbatim in the
# story. Nothing here is ever printed into a prompt as a sentence.
_EXCUSE_REGISTERS = (
    ("incomprehension", (
        # "you don't understand" / "nobody knows" - the listener cannot grasp it
        (r"\b(you|they|nobody|no one|anyone|people|he|she)\b",
         r"\b(understand|understands|understood|grasp|appreciate|judge|imagine)\b",
         r"\b(don'?t|didn'?t|can'?t|couldn'?t|won'?t|never|no|not|without|weren'?t|"
         r"wouldn'?t|doesn'?t)\b"),
        (r"\b(complicated|more complicated|not that simple|not simple|too complex|"
         r"hard to explain|hard to understand|easier said)\b",),
        (r"\bweren'?t there\b",),
        (r"\b(easy|easier) (for you|to judge|to sit|to say)\b",),
        # "you have no idea" is this register; "I had no idea" is a claim of
        # ignorance and "He had no idea" is not the speaker's move at all.
        (r"\b(you|nobody|no one)\b", r"\bno idea\b"),
        # Restored: dropped by the first pass of this rewrite. The frame above needs a
        # negative, and "nobody could understand" has none.
        (r"\bnobody could (understand|know)\b",),
        (r"\bmore complicated than\b",),
        (r"\bit wasn'?t that simple\b",),
    )),
    ("they_earned_it", (
        (r"\b(he|she|they|it) deserved\b",),
        (r"\bdeserved (it|that|every)\b",),
        (r"\bhad it coming\b",),
        (r"\bafter what (they|he|she) (did|put)\b",),
        (r"\bwhat (they|he|she) made me\b",),
        (r"\b(they|he|she) (pushed|provoked|forced|drove|made) me\b",),
        (r"\bleft me no (choice|option)\b",),
        (r"\bbecause of (them|him|her)\b",),
        (r"\btheir fault\b",),
        (r"\bafter (everything|all) (they|he|she)\b",),
    )),
    ("in_my_shoes", (
        # "would have DONE THE SAME" - "same" is load-bearing. Without it the frame
        # fired on "I can't believe you'd do that for me".
        (r"\b(anyone|anybody|everyone|most people)\b",
         r"\b(would|'?d) (have )?(done|do|act(ed)?|react(ed)?|behav)\w*\b",
         r"\b(same|too|as well)\b"),
        (r"\bin my (shoes|position|place|situation)\b",),
        # Restored: the old list had the third person and the animal/role quantifiers.
        (r"\b(anyone|anybody|you|people) (in|with) "
         r"(my|his|her|their|the same)\b",),
        (r"\bwould (you|anyone|anybody|they) (have )?(done|do) (the )?same\b",),
        (r"\b(any parent|any mother|any father|any boss|any sibling) would\b",),
        (r"\bwould do the same\b",),
        # Kept verbatim: a 120b draft wrote exactly this, and the self-test pins it.
        (r"\bi wasn'?t the first\b",),
    )),
    ("power", (
        (r"\bshow (them|him|her|everyone|anyone)\b",),
        (r"\bwho'?s in charge\b",),
        (r"\b(where the power|who (really )?has the power)\b",),
        (r"\bput (them|him|her) in their place\b",),
        (r"\bremind (them|him|her|everyone|anyone)\b",),
        (r"\bwho (they|he|she) (were|was) dealing with\b",),
        (r"\b(keep|take|hold) control\b",),
        (r"\bi needed the (power|control)\b",),
        (r"\bhad to (show|prove)\b",),
        # "I still own the consulting firm" - a 20b draft's own wording, and the
        # self-test pins it. "I still HAVE" is deliberately absent: it is a statement
        # of what the speaker kept, not a claim about where the power sat.
        (r"\bi (still )?(own|run|rule|hold) (the|my)\b",),
        (r"\b(in charge|call the shots|made the call)\b", r"\b(i|me|my|myself)\b"),
        (r"\bi was the one (in charge|who decided)\b",),
    )),
    ("high_road", (
        # virtue: I was the bigger person
        (r"\bbigger person\b",),
        (r"\b(high road|the mature (one|thing)|was the adult|the reasonable one|"
         r"being reasonable)\b",),
        # "kept?" is "kep" plus an optional "t", so it never matched
        # "keep the peace" - the move a villain most often claims.
        (r"\b(keep|keeps|kept|keeping) the peace\b",),
        (r"\b(took|take|taking) the blame\b",),
        (r"\brise above\b",),
        (r"\b(did|do|doing) the right thing\b",),
        (r"\bi (know|knew) i (wasn'?t|am not|was not) the one in the wrong\b",),
        # duty / role: the job did it, not me. A bare "my job" was tried and dropped:
        # it fired on "after my job fell apart", which is not a duty claim.
        (r"\b(just|only) doing my job\b",),
        (r"\b(my duty|my responsibility|part of the job|doing my job|did my job)\b",),
        (r"\b(standard procedure|company policy|the policy (is|was) clear|"
         r"rules are rules|by the book)\b",),
        # necessity / self-preservation: the move the five registers fold into "the
        # reasonable one" - I did what had to be done. FIRST PERSON ONLY and no bare
        # "the only way": the loose version fired on "the impound office had no
        # choice" and on lessons like "the only way to get justice is to gather
        # evidence".
        (r"\b(i (had|needed) to|i had no (choice|option)|it was necessary|"
         r"i did what (i had|needed) to do)\b",),
        # Restored: both were in the phrase list and neither is covered above.
        (r"\bthe one in the wrong\b",),
        (r"\bi was the one (keeping|holding)\b",),
        # First person only: "he was protecting his lease" is not the speaker's move.
        (r"\bi (was|am) protecting\b",),
        (r"\b(i was|i am) the reasonable\b",),
    )),
)
# Checked most-specific-first, because high_road's necessity cue ("I had to ...") is
# the broadest of the five: "I had to show where the power really lay" is the power
# move, not the high road.
_EXCUSE_REGISTER_ORDER = ("incomprehension", "they_earned_it", "in_my_shoes",
                          "power", "high_road")
# A frame is a conjunction; a register matches when ANY of its frames does. Compiled
# once, in the order the matcher walks them.
_EXCUSE_REGISTER_FRAMES = tuple(
    (name, tuple(tuple(re.compile(p, re.I) for p in frame) for frame in frames))
    for name, frames in sorted(_EXCUSE_REGISTERS,
                               key=lambda kv: _EXCUSE_REGISTER_ORDER.index(kv[0])))
# The exact phrasings, kept as their own table because the TITLE audit reads a title,
# where a by-meaning frame has already proven too permissive. It only ever wants
# wording, so it keeps the wording table.
_EXCUSE_PHRASES = (
    ("incomprehension",
     (r"\byou don'?t understand\b", r"\bnobody understands\b", r"\bno one understands\b",
      r"\byou weren'?t there\b", r"\byou can'?t understand\b", r"\beasy to judge\b",
      r"\b(it|it all|this) (is|was) complicated\b", r"\bmore complicated than\b",
      r"\bit wasn'?t that simple\b", r"\bhard to explain\b",
      r"\bnobody could (understand|know)\b", r"\byou have no idea\b")),
    ("high_road",
     (r"\bbigger person\b", r"\bthe high road\b", r"\bthe mature one\b",
      r"\bwas the adult\b", r"\btook the blame\b", r"\brise above\b",
      r"\bthe reasonable one\b", r"\bkept the peace\b", r"\bthe one in the wrong\b",
      r"\bi was the one (keeping|holding)\b", r"\bi did the right thing\b",
      # "I wasn't being unfair, the policy is clear" - the same move as taking the
      # high road: the rule did it, not me.
      r"\bstandard procedure\b", r"\bthe policy is clear\b",
      r"\bjust doing my job\b", r"\brules are rules\b")),
    ("in_my_shoes",
     (r"\bin my shoes\b", r"\bin my position\b", r"\byou'?d have done\b",
      r"\byou would have done\b", r"\bwould do the same\b", r"\banyone would\b",
      r"\banyone else would\b", r"\bany parent would\b",
      # "I wasn't the first to take credit" and "a decision anyone in his position
      # would make" are this register as a 120b draft actually wrote it.
      r"\bi wasn'?t the first\b",
      r"\banyone (else )?in (his|her|my|their) (position|shoes|situation)\b")),
    ("they_earned_it",
     (r"\b(he|she|they) deserved\b", r"\bdeserved (it|that|every)\b",
      r"\bhad it coming\b", r"\bafter what (they|he|she) (did|put)\b",
      r"\bwhat (they|he|she) made me\b",       r"\bleft me no (choice|option)\b",
      r"\bafter (everything|all) (they|he|she)\b", r"\bthey pushed me\b",
      r"\bbecause of (them|him|her)\b")),
    ("power",
     (r"\bshow (them|him|her)\b", r"\bwho'?s in charge\b", r"\bwhere the power\b",
      r"\bwho (really )?has the power\b", r"\bput (them|him|her) in their place\b",
      r"\bremind (them|him|her)\b",
      r"\bwho (they|he|she) (were|was) dealing with\b",
      r"\bhad to (keep|take) control\b", r"\bi needed the (power|control)\b",
      # "I had to show that I could be decisive" and "I still own the consulting
      # firm" are this register - who holds the power - in a model's own words.
      r"\bhad to show\b", r"\bi still (own|have|run|rule|hold)\b",
      r"\bi was the one (in charge|who decided)\b")),
)


# Flat and COMPILED, for every consumer that only needs "does this wording belong to a
# prose register" - the title audit and its scoping self-test read it this way and call
# .search() on the result. Deliberately still the phrase table: widening it would move
# the title bar, and the self-test pins that it has not moved.
_EXCUSE_REGISTER_RES = tuple(
    (name, tuple(re.compile(p, re.I) for p in pats))
    for name, pats in _EXCUSE_PHRASES)

# A negation inverts the claim: "I didn't think she deserved to lose her job" is not
# they_earned_it, and "I didn't think anyone would read them" is not in_my_shoes. The
# phrase list counted both as registers, which is why two accounts used to pass that
# should not.
_REGISTER_NEG = (r"(didn'?t|did not|doesn'?t|does not|don'?t|do not|never|"
                 r"wasn'?t|was not|no one|nobody)")


def _register_cue_negated(s: str, cue: str) -> bool:
    m = re.search(cue, s, re.I)
    if not m:
        return False
    return bool(re.search(_REGISTER_NEG + r"[^.;:]{0,40}$", s[: m.start()], re.I))


def excuse_registers(s: str) -> list:
    """Which of the five registers this sentence is spoken in, BY MEANING.

    ONE register per sentence, because one sentence makes one excuse move: letting a
    sentence count twice let "I needed to remind everyone who was in charge" supply
    both high_road and power and satisfy the two-register gate on its own.

    A question is skipped. The mandated closing question ("What would you do if...?")
    reads as in-my-shoes to a matcher and would hand out a free register to every
    account the house rule requires to ask one.
    """
    body = (s or "").strip().translate(_PLAIN_PUNCT)
    if body.endswith("?"):
        return []
    for name, frames in _EXCUSE_REGISTER_FRAMES:
        for frame in frames:
            if all(p.search(body) for p in frame):
                if len(frame) == 1 and _register_cue_negated(body, frame[0].pattern):
                    continue
                return [name]
    return []


def _is_excuse_sentence(s: str) -> bool:
    """One sentence's excuse status, by the same rules the spine uses."""
    body = (s or "").strip().translate(_PLAIN_PUNCT)
    if excuse_registers(body):
        return True
    if body.endswith("?"):
        return False
    return justify_sentence(body)


# ---------------------------------------------------------------------------
# titles (all three accounts)
# ---------------------------------------------------------------------------
# The title is not a label printed above the video: the pipeline speaks it first
# ("title. script"), so it is the opening two seconds of the story. That makes it
# the one line the viewer is guaranteed to hear, which is why it is counted here
# rather than left to the writer's judgement.
#
# Three duties, one per account, because the three accounts are doing three
# different jobs:
#
#   narrator  - state the wrong and how it ended. The viewer is told the vindication
#               on purpose: the title is the summary they decide on, so knowing what
#               came back is the point, not a spoiler. Never how the narrator got there.
#   villain   - the admission first, plainly, then the hint of the excuse. It reads
#               as regret, never as triumph and never as a denial.
#   bystander - what they saw from where they stood, lightly, as if it is not their
#               problem. No outrage on anyone's behalf.
#
# What this replaces, measured on the live pipeline: hook titles built to a
# curiosity gap ("Landlord put me through 3 years of hell.", "Tricking My Slacker
# Coworker into Sabotaging Himself"). Those are scroll-stoppers. These are
# summaries with a voice, which is what was asked for.
TITLE_MAX_CHARS = 72
TITLE_MAX_WORDS = 15

# Outcome vocabulary, and a REQUIREMENT rather than a ban: the title has to say how
# it ended, so this is what proves it did. Every construction carries its own
# DIRECTION, because the rule is "the other side was made to answer", not "a verdict
# word appears in the line". Two tables, so the vocabulary is edited in one place:
#
#   _TITLE_ANSWERED - what the other side copped: banned, fined, revoked, evicted...
#   _TITLE_RESTORED - what came back to the narrator, which no lost fight could give.
#
# Three kinds of word are deliberately absent, and each one used to pass:
#
#   - words for what happened to the NARRATOR ("fired", "lost", "demoted", "blamed").
#     They sit on their side of the fight, so "I was blamed and fired" scored as an
#     ending while naming none.
#   - verdict words that can point either way. "audit", "ordered" and "ruled" say an
#     authority moved, not which way, so "The audit blamed me and I lost my shift"
#     passed on the word "audit" while telling the listener the narrator lost. "won"
#     goes the same way: "I won the argument" is a victory, not a vindication.
#   - tension furniture that is not an outcome at all: "never again", "the look on",
#     "turns out", "in the end". They close a hook; they never say who answered.
_TITLE_ANSWERED = (
    "banned|fined|sacked|fired|suspended|expelled|barred|dismissed|evicted|stripped|"
    "revoked|reprimanded|arrested|prosecuted|sued"
)
_TITLE_RESTORED = "reinstated|exonerated|cleared|refunded|repaid|reimbursed|overturned"

# What it took off them, shared by both tables: the narrator says "he lost his job",
# the offender "I lost my job". One list, so "I lost my temper" passes neither.
_TITLE_COST_LOSSES = (
    "job|career|licence|license|registration|promotion|reputation|home|flat|house|"
    "contract|shift|pay|deposit|pension|practice|business|family|marriage|name"
)
_TITLE_OUTCOME_RES = (
    # It landed on the other side: "the board banned him", "revoked his licence".
    r"\b(?:%s) (?:him|her|them|his|her|their)\b" % _TITLE_ANSWERED,
    # ...or they are its subject: "he was fined".
    r"\b(?:he|she|they) (?:was|were|got|has been|had been) (?:%s)\b" % _TITLE_ANSWERED,
    # ...or the narrator got them there: "I got my cousin kicked out", "the board
    # made my family repay me".
    r"\b(?:got|had|made) (?:him|her|them|my \w+) (?:%s|kicked out|repay|pay|refund|"
    r"repair)\b" % _TITLE_ANSWERED,
    # ...or an authority was set on them: "I got the city to fine her".
    r"\bto (?:fine|ban|sack|fire|evict|charge|prosecute|sue|refund|repay) "
    r"(?:him|her|them)\b",
    # "found" only counts with a verdict after it: "I found his keys" is not an ending.
    r"\bfound (?:him|her|them) (?:liable|guilty|at fault)\b",
    r"\b(?:was|were|been) found (?:liable|guilty|at fault)\b",
    # What came back to the narrator: "the audit cleared me", "reinstated",
    # "I got my deposit back", "the court ruled in my favour".
    r"\b(?:%s) (?:me|my)\b" % _TITLE_RESTORED,
    r"\b(?:was|were|been|got) (?:%s)\b" % _TITLE_RESTORED,
    r"\b(?:got|had) (?:it|them|him|her|mine|my \w+) back\b",
    r"\bpaid me back\b",
    r"\bruled in my favou?r\b",
    # ...or the wrongdoer is the one who paid: "it cost him his licence", the mirror
    # of the offender's own "it cost me my licence".
    r"\bcost (?:him|her|them) (?:his|her|their) \w+",
    r"\bcost (?:him|her|them) \$?[\d,]+",
    # ...or it took something off them, or their own people turned. Both name the
    # other side as the one who paid, so neither can pass the narrator's own loss.
    r"\b(?:he|she|they) lost (?:his|her|their) (?:%s)\b" % _TITLE_COST_LOSSES,
    r"\b(?:our|his|her|their|the) family cut (?:him|her|them) off\b",
)
# What it cost the offender. This is the mirror of the narrator's list: the same
# verbs and the same losses, but seen from the other end of the sentence, where being
# banned IS the ending. Two tables, one for the verdict that landed on them and one
# for what it took off them, so "I lost my temper" cannot pass as "I lost my job".
_TITLE_COST_RES = (
    # What they copped: "I was fined", "the board banned me", "revoked my licence".
    r"\bI (?:was|got|have been|had been) (?:%s)\b" % _TITLE_ANSWERED,
    r"\b(?:%s) (?:me|my)\b" % _TITLE_ANSWERED,
    r"\bI got (?:kicked out|thrown out|let go)\b",
    # What it took off them: "I lost my job", "it cost me the promotion".
    r"\bI lost (?:my|the) (?:%s)\b" % _TITLE_COST_LOSSES,
    r"\bcost me (?:my|the) (?:%s)\b" % _TITLE_COST_LOSSES,
    r"\bcost me \$?[\d,]+\b",
    r"\bmy \w+(?: \w+)? (?:was|got) (?:revoked|suspended|cancelled|canceled|"
    r"terminated|withdrawn|taken)\b",
    # What they are still paying: "I had to repay", "I owe $3,500".
    r"\bI (?:had|have) to (?:pay|repay|refund|repair|reimburse)\b",
    r"\bI owe \$?[\d,]+\b",
    # ...and the cost as trust that does not come back, which no other line covers:
    # "nobody trusts me now" is a reputation gone without the word reputation.
    r"\bnobody (?:trusts|will trust) me\b",
)
# The narrator's title now answers the offender's: the wrong first, what it cost them
# last. So the ending cannot arrive in the opening clause - a line that starts on the
# punishment ("I got my cousin kicked out over a drying rack") has spent itself before
# it has said what was done, and the listener hears the verdict first.
_TITLE_CLAUSE_RE = re.compile(r",|;|\u2014|--|\band\b|\bso\b|\bbut\b|\buntil\b|\bthen\b",
                              re.I)

# Hook furniture from the style this replaces. A descriptive title must not smuggle
# any of it back in: a question mark or a promise of drama is not a summary.
_TITLE_HOOK_RES = (
    r"\byou won'?t believe\b", r"\bwait (?:until|till|for)\b", r"\bthen everything changed\b",
    r"\bhere'?s (?:why|the)\b", r"\bwatch what happens\b", r"\bbrace yourself\b",
    r"\bthe (?:craziest|wildest|most insane|pettiest)\b", r"\bgrab a\b", r"\bpopcorn\b",
    r"\blet me tell you\b", r"\bso this happened\b", r"\byou need to (?:hear|know|see)\b",
    r"\bstorytime\b", r"\bnot clickbait\b",
)

# Outrage vocabulary for the onlooker. They are telling you what they saw, not
# staging a reaction to it. Deliberately kept out of the prompt text as well as
# checked here - naming a banned word is how it ends up in the output.
_TITLE_DRAMA_RES = (
    r"\bhorrif", r"\bfurious\b", r"\bbetrayed\b", r"\bdestroyed\b", r"\bdevastat",
    r"\bheartbreak", r"\bshocked\b", r"\bnightmare\b", r"\bunforgivable\b",
    r"\boutraged\b", r"\bsickened\b", r"\bdisgusting\b",
)

# The framing is supposed to carry which account this is, so a label is a defect.
_TITLE_LABEL_RE = re.compile(
    r"\b(?:villain|villain'?s|bystander|side character|pov|his side|her side|"
    r"their side|the other side|part \d)\b", re.I)

# What an onlooker does in their own account: they saw, watched, stood there, said
# nothing. A title with no such verb is describing the event, not witnessing it.
_TITLE_OBSERVER_RE = re.compile(
    r"\b(saw|seen|watched|heard|stood|sat|noticed|knew|kept|listened|looked|there "
    r"when|had the)\b", re.I)

_TITLE_ACCOUNTS = ("origin", "villain", "bystander")


def _title_clean(s: str) -> str:
    """One collapsed line, without the quotes a model likes to wrap a title in."""
    return " ".join((s or "").split()).strip(" \"'\u201c\u201d\u2018\u2019")


def title_texts(raw) -> dict:
    """Normalise a model reply into {account: title}, tolerating bare strings."""
    out: dict = {}
    if not isinstance(raw, dict):
        return out
    for key in _TITLE_ACCOUNTS:
        v = raw.get(key)
        if isinstance(v, dict):
            v = v.get("title")
        if isinstance(v, str) and v.strip():
            out[key] = _title_clean(v)
    return out


def load_family_texts(folder) -> dict:
    """The three finished stories of one family, for titling an existing folder."""
    texts: dict = {}
    for key, fname in (("origin", "origin.md"), ("villain", "villain_pov.md"),
                       ("bystander", "bystander_pov.md")):
        p = Path(folder) / fname
        if p.exists():
            body = p.read_text(encoding="utf-8").strip()
            if body:
                texts[key] = body
    return texts


def _title_first_hit(title: str, patterns) -> int | None:
    """Earliest character position of any pattern, or None.

    Handles compiled and raw patterns side by side: the excuse registers arrive
    compiled and the justify list is raw, and re.search() raises ValueError when a
    compiled pattern is passed together with flags.
    """
    best = None
    for p in patterns:
        m = p.search(title) if hasattr(p, "search") else re.search(p, title, re.I)
        if m and (best is None or m.start() < best):
            best = m.start()
    return best


# The villain's title opens with the act itself. The remorse vocabulary above was
# written for the villain's PROSE, where an admission is a felt beat - "I was wrong",
# "I regret it", "I let her down". A title is fifteen words: it names the deed and
# hints at the excuse, so its admission arrives as a plain act - "I siphoned water
# from the main line", "I overpaid the rank by $12,000", "I framed Jared". Not one of
# the remorse phrasings matches that shape, so five families on disk were scored as
# admitting nothing while their villains named the deed in the first four words.
#
# The test is structural: the title opens on "I" + a past-tense action verb. The
# exclusion list is the whole point of it - states, modals and mental verbs are how a
# DEFENCE opens, and a defence is exactly what this rule exists to catch
# ("I had to protect myself", "I was upset about it", "I needed the money").
_TITLE_ACT_STATES = (
    "was", "were", "am", "is", "are", "be", "been", "being",
    "had", "has", "have", "knew", "know", "felt", "feel", "thought", "think",
    "wanted", "want", "needed", "need", "hoped", "hope", "believed",
    "believe", "wondered", "did", "could", "would", "should", "might", "must",
    # Mental or observational, so not an act committed: "I tried to hide it" is the
    # excuse side of the ledger, and "I heard" / "I saw" belong to the onlooker.
    "tried", "saw", "heard", "kept", "told", "seemed",
)
# Past-tense action verbs that do not end in "ed". Ordinary acts this account commits.
_TITLE_ACT_IRREGULAR = (
    "took", "stole", "lied", "let", "made", "paid", "overpaid", "underpaid",
    "sold", "gave", "left", "broke", "cut", "hid", "ran", "won", "lost",
    "found", "brought", "caught", "chose", "spent", "sent", "built", "threw",
    "wrote", "drove", "hit", "put", "shut", "withheld", "tore",
)
_TITLE_ACT_OPENER_RE = re.compile(
    r"^\s*(?:so\s+|well,?\s+|look,?\s+|okay,?\s+)?(?:i|we)\s+([a-z']+)", re.I)


def _title_act_open(title: str) -> int | None:
    """Where the title names the act in its opening words, or None.

    Returns a character position so it can be ordered against the excuse by the
    same rule the remorse vocabulary is ordered by.
    """
    m = _TITLE_ACT_OPENER_RE.match(title)
    if not m:
        return None
    verb = m.group(1).lower()
    if verb.startswith(("didn", "wasn", "weren", "couldn", "wouldn", "shouldn",
                        "don", "doesn")):
        return None
    if verb in _TITLE_ACT_STATES:
        return None
    if verb.endswith("ed") or verb in _TITLE_ACT_IRREGULAR:
        return m.start(1)
    return None


# The hint of the excuse, as a title can actually carry it in fifteen words: a
# purpose clause ("to keep my garden alive", "to protect my house") or a cause
# ("because the rent was rising"). Deliberately scoped to the title audit by living
# in _title_excuse_res and not in _EXCUSE_REGISTERS - the villain's prose is judged
# by those registers, and widening them would move the bar its drafts are measured
# against, which is a separate decision.
_TITLE_HINT_PATTERNS = (
    r"\bso (?:i|we) could\b", r"\bso (?:i|we) (?:didn'?t|wouldn'?t|had to)\b",
    r"\bto (?:keep|save|protect|hold|pay|feed|help|prove|show|stop|avoid|fix|cover|"
    r"stay|afford|survive|get)\b",
    r"\bfor (?:my|our) (?:family|kids|children|mother|father|sister|brother|son|"
    r"daughter|house|home|business|job|future|life)\b",
    r"\bbecause\b", r"\bafter (?:he|she|they)\b",
)
_TITLE_HINT_RES = tuple(re.compile(p, re.I) for p in _TITLE_HINT_PATTERNS)


def _title_excuse_res():
    return tuple(p for _name, pats in _EXCUSE_REGISTER_RES for p in pats) \
        + tuple(_JUSTIFY_PATTERNS) + _TITLE_HINT_RES


def _title_shape_issues(title: str, account: str) -> tuple[list, dict]:
    """Length, voice and furniture checks shared by the three accounts."""
    issues: list = []
    facts: dict = {"title": title, "chars": len(title), "words": len(title.split())}
    if facts["chars"] > TITLE_MAX_CHARS or facts["words"] > TITLE_MAX_WORDS:
        issues.append("it runs %d characters and %d words; the cap is %d and %d, so it "
                      "survives the truncated view on a phone and one spoken breath."
                      % (facts["chars"], facts["words"], TITLE_MAX_CHARS, TITLE_MAX_WORDS))
    hooks = [p for p in _TITLE_HOOK_RES if re.search(p, title, re.I)]
    if "?" in title or "!" in title:
        hooks.append("a question or exclamation mark")
    # A title that opens on an interrogative word is a question even when the model
    # drops the punctuation, which is how it arrives often enough to be worth catching.
    if re.match(r"(?i)^(?:why|how|what|when|where|who|whose|did|do|does|is|are|was|"
                r"were|should|could|would|can)\b", title):
        hooks.append("an interrogative opening")
    facts["hook_hits"] = hooks
    if hooks:
        issues.append("it is written as a hook, not a summary. Remove: %s."
                      % "; ".join(hooks))
    # The channel's own label ("[FULL STORY]", "[TEST]") is added by the publishing
    # pipeline. The niche's titles do open with one, so the mined card says so, and a title
    # carrying its own would be labelled twice - which the label regex below does not catch,
    # because it looks for role words, not brackets.
    _bracket = re.match(r"^\s*[\[\(][^\]\)\n]{1,40}[\]\)]", title)
    facts["bracket_tag"] = _bracket.group(0).strip() if _bracket else ""
    if _bracket:
        issues.append("it opens with a bracketed tag (\"%s\"). The publishing pipeline "
                      "adds the channel's own label, so the title itself carries none."
                      % _bracket.group(0).strip())
    label = _TITLE_LABEL_RE.search(title)
    facts["label_hit"] = label.group(0) if label else ""
    if label:
        issues.append("it labels the account (\"%s\"). The framing has to carry that, "
                      "so drop the label." % label.group(0))
    first_person = bool(re.search(r"\b(i|i'?m|my|me|mine|we|our|us)\b", title, re.I))
    facts["first_person"] = first_person
    if not first_person:
        issues.append("it is not in the first person, and this account is told by %s "
                      "in their own voice." % {"origin": "the narrator",
                                               "villain": "the person who did it",
                                               "bystander": "the person who watched"}[account])
    return issues, facts


# Variety is a property of the SET, not of a title. Nine stories that all close "and it
# cost me ..." pass every per-title rule and still read as one template, so this counts
# the repeated formula across families. Deliberately not part of title_audit: no single
# title is scored any differently, and the only thing that can fail here is the set.
_TITLE_FRAME_WORDS = 3


def _title_closing_frame(title: str, account: str) -> str | None:
    """What carries this account's payoff: the ending, or for an onlooker the seeing.

    Origin and villain are read off the end of the line - the outcome ("it cost him")
    and the cost ("he lost his licence") - as the first _TITLE_FRAME_WORDS of the clause
    they arrive in. An onlooker has no ending vocabulary at all, so their formula is the
    lead-in to the watching itself ("I watched Ethan", "We saw Raj"): the frame runs
    from the start of the line through the witnessing verb, because that lead-in IS the
    template and the object after it is the family's own.
    """
    if account == "bystander":
        hit = _TITLE_OBSERVER_RE.search(title or "")
        if hit is None:
            return None                # no witnessing is title_audit's problem
        return " ".join(re.findall(r"[a-z']+", title[:hit.end()].lower())) or None
    res = _TITLE_OUTCOME_RES if account == "origin" else _TITLE_COST_RES
    at = _title_first_hit(title, res)
    if at is None:
        return None                    # a title with no ending is title_audit's problem
    before = [m for m in _TITLE_CLAUSE_RE.finditer(title) if m.start() < at]
    start = before[-1].end() if before else 0
    words = re.findall(r"[a-z']+", title[start:].lower())
    return " ".join(words[:_TITLE_FRAME_WORDS]) or None


def title_frames(titles_by_family: dict) -> dict:
    """Count the repeated frame across families, one account at a time."""
    frames: dict = {account: {} for account in _TITLE_ACCOUNTS}
    for family, titles in titles_by_family.items():
        for account, title in (titles or {}).items():
            if account not in frames:
                continue
            frame = _title_closing_frame(title or "", account)
            if frame:
                frames[account].setdefault(frame, []).append(family)
    # A formula on more than a third of the stories is a template rather than a voice.
    # The floor of two keeps the rule meaningful on a small set without inventing one.
    limit = max(2, len(titles_by_family) // 3)
    repeated = {account: {frame: fams for frame, fams in seen.items()
                          if len(fams) > limit}
                for account, seen in frames.items()}
    repeated = {account: over for account, over in repeated.items() if over}
    return {"frames": frames, "limit": limit, "repeated": repeated,
            "ok": not repeated}


# The audits above read one title at a time, so none of them can see that a title is
# telling a DIFFERENT family's story. "My landlord cut the Wi-Fi, so I got the city to
# fine her $3,500" passed every shape rule inside a warranty story that never had a
# landlord, a router or that money - the rules only asked how the line was built, never
# what it was about. This compares a title with the family it belongs to.
#
# Only facts are compared, never phrasing. A title may paraphrase freely; it may not
# name money, an authority or a person the family does not have. That leaves one honest
# gap: a wrong OBJECT with no wrong name, amount or authority behind it ("my garden hose")
# is not detectable this way and is left to the reader.
_TITLE_AUTHORITIES = (
    "board", "panel", "committee", "department", "agency", "bureau", "commission",
    "tribunal", "regulator", "ombudsman", "inspector", "inspectorate", "council",
    "city", "county", "borough", "town hall", "court", "judge", "magistrate", "police",
    "sheriff", "landlord", "landlady", "letting agent", "company", "employer", "manager",
    "management", "builder", "insurer", "bank", "hoa",
)


def _title_figures(text: str) -> set:
    """Written figures as numbers, so "$3,500" and "3,500.00" compare as one."""
    out = set()
    for m in re.findall(r"\$?\d[\d,]*(?:\.\d+)?", text or ""):
        digits = re.sub(r"[^\d.]", "", m).split(".")[0]
        if digits:
            out.add(str(int(digits)))
    return out


def _title_mentions(text: str, term: str) -> bool:
    return bool(re.search(r"\b%s(?:'s|es|s)?\b" % re.escape(term), text or "", re.I))


def title_truth_issues(titles: dict, texts: dict, bible: dict | None = None,
                       others=None) -> dict:
    """Per account: the lines that name something this family never had.

    The money: a figure the family's own account never states. The authority: a board,
    regulator, landlord or court this family never mentions. The people: a name another
    family's bible gives someone, which this family never mentions - only checked when
    those bibles are passed in, since one family cannot know the other families' names.

    `others` is a list of (family name, its bible).
    """
    source = " ".join(str(t or "") for t in (texts or {}).values())
    if bible:
        source += " " + json.dumps(bible, ensure_ascii=False)
    figures = _title_figures(source)
    strangers: dict = {}
    for name, other_bible in (others or ()):
        other_bible = other_bible or {}
        people = [other_bible.get("narrator") or {}, other_bible.get("villain") or {}]
        people += list(other_bible.get("side_characters") or [])
        for person in people:
            full = str((person or {}).get("name") or "").strip()
            first = full.split()[0] if full else ""
            if first and not _title_mentions(source, first):
                strangers.setdefault(first, name)
    out: dict = {}
    for account, title in (titles or {}).items():
        if not title:
            continue
        issues: list = []
        for figure in sorted(_title_figures(title)):
            if figure not in figures:
                issues.append("it names $%s, and this family's own account never has that "
                              "figure, so the money belongs to another story."
                              % "{:,}".format(int(figure)))
        for term in _TITLE_AUTHORITIES:
            if _title_mentions(title, term) and not _title_mentions(source, term):
                issues.append("it names the %s, and this family's own account never has "
                              "one, so the authority belongs to another story." % term)
        for name, family in sorted(strangers.items()):
            if _title_mentions(title, name):
                issues.append("it names %s, who belongs to %s and never appears here."
                              % (name, family))
        if issues:
            out[account] = issues
    return out


def _title_truth_lines(truth: dict | None) -> list:
    """Those findings shaped like the repair prompt's other edits."""
    named = {"origin": "the narrator's title", "villain": "the title of the person who "
             "did it", "bystander": "the onlooker's title"}
    return ["%s: %s" % (named[account], issue)
            for account, issues in (truth or {}).items()
            for issue in issues]


def _titles_audited(titles: dict, texts: dict, bible: dict | None) -> dict:
    """The shape audit plus the truth audit, as one verdict on this family."""
    audit = title_audit(titles)
    truth = title_truth_issues(titles, texts, bible)
    if truth:
        audit["truth"] = truth
        audit["violations"] = (int(audit.get("violations") or 0)
                               + sum(len(v) for v in truth.values()))
        audit["ok"] = False
    return audit


def title_audit(titles: dict) -> dict:
    """Score the three titles against their three duties.

    Every rule here is one a listener would notice, and every one is counted rather
    than advised, because the writer scores its own work generously.
    """
    out: dict = {}
    violations = 0
    for account in _TITLE_ACCOUNTS:
        if account not in titles:
            continue
        title = titles[account]
        issues, facts = _title_shape_issues(title, account)
        if account == "origin":
            # Record what matched, not which pattern matched: the stored record then
            # shows the phrase that proved the ending ("banned him"), which is what
            # anyone reading it back is checking.
            outcome = []
            for _pattern in _TITLE_OUTCOME_RES:
                _m = re.search(_pattern, title, re.I)
                if _m:
                    outcome.append(_m.group(0))
            facts["outcome_hits"] = outcome
            if not outcome:
                issues.append("it never says how it ended. The narrator's title states the "
                              "wrong and the vindication on the same line - who was made "
                              "to answer, what came back - so the listener knows the ending "
                              "before they commit to the story.")
            else:
                _at = _title_first_hit(title, _TITLE_OUTCOME_RES)
                _split = _TITLE_CLAUSE_RE.search(title)
                facts["ending_second"] = bool(_split is not None and _at is not None
                                              and _at > _split.start())
                if not facts["ending_second"]:
                    issues.append("the ending arrives before the wrong does, so the line "
                                  "opens on the punishment. The wrong comes first and what "
                                  "it cost them comes last.")
        elif account == "villain":
            adm = _title_first_hit(title, _ADMIT_PATTERNS)
            act = _title_act_open(title)
            if act is not None and (adm is None or act < adm):
                # A title names the deed; it does not confess a feeling. See
                # _title_act_open. The earlier of the two wins, because "I owe $3,500" in
                # the cost clause is a debt, not where the line admits anything.
                adm = act
            exc = _title_first_hit(title, _title_excuse_res())
            cost = _title_first_hit(title, _TITLE_COST_RES)
            denial = [p for p in _DENY_PATTERNS if re.search(p, title, re.I)]
            facts.update({"admission": adm is not None, "excuse": exc is not None,
                          "cost": cost is not None,
                          "act_open": act is not None,
                          "admission_first": (adm is not None
                                              and (exc is None or adm < exc)),
                          "denial_hits": denial})
            if denial:
                issues.append("it denies the feeling. That is the failure this account "
                              "exists to avoid - it can carry an excuse, never a denial.")
            if adm is None:
                issues.append("it never admits anything, so the listener meets a defence. "
                              "It has to open by naming what they did.")
            if exc is None:
                issues.append("it carries no trace of the excuse, so it reads as a flat "
                              "confession rather than a person defending themselves.")
            if adm is not None and exc is not None and exc < adm:
                issues.append("the excuse arrives before the admission, so the listener "
                              "meets the defence first. The admission comes first, always.")
            if cost is None:
                issues.append("it never says what it cost them, so the listener never "
                              "learns how this ended for them. Close on it: the licence "
                              "gone, the job gone, the family that will not have them back.")
            elif exc is not None and cost < exc:
                issues.append("what it cost them arrives before the excuse, so the ending "
                              "lands in the middle of the line and the title stops being a "
                              "confession. The cost comes last.")
        elif account == "bystander":
            drama = [p for p in _TITLE_DRAMA_RES if re.search(p, title, re.I)]
            observer = bool(_TITLE_OBSERVER_RE.search(title))
            facts.update({"drama_hits": drama, "observer": observer})
            if drama:
                issues.append("it is outraged on someone else's behalf. This account is "
                              "light and slightly amused - it is not their problem. "
                              "Remove: %s." % "; ".join(drama))
            if not observer:
                issues.append("it reports the event rather than witnessing it. It needs "
                              "the onlooker's own action in it - what they saw, where they "
                              "stood, what they did not say.")
        facts["issues"] = issues
        facts["ok"] = not issues
        violations += len(issues)
        out[account] = facts

    dupes = {}
    for account, facts in out.items():
        key = facts["title"].lower()
        dupes.setdefault(key, []).append(account)
    for key, accounts in dupes.items():
        if len(accounts) > 1:
            for account in accounts:
                out[account]["issues"].append(
                    "this title is word-for-word another account's; the three accounts "
                    "must not share a title.")
                out[account]["ok"] = False
                violations += 1
    out["accounts"] = len([a for a in _TITLE_ACCOUNTS if a in out])
    out["violations"] = violations
    out["ok"] = violations == 0
    return out


def title_issues(a: dict) -> list:
    """The audit's findings as edits, prefixed so one call can fix all three."""
    named = {"origin": "the narrator's title", "villain": "the title of the person "
             "who did it", "bystander": "the onlooker's title"}
    issues = []
    for account in _TITLE_ACCOUNTS:
        facts = a.get(account)
        if not facts:
            continue
        for i in facts.get("issues") or []:
            issues.append("%s: %s" % (named[account], i))
    return issues


def title_shortfall(a: dict) -> int:
    """What is wrong with the three titles, as a count. 0 means they land."""
    return int(a.get("violations") or 0)


def title_prompts(texts: dict, style_card: dict | None,
                  onlookers: int = 0,
                  arch: dict | None = None) -> tuple[str, str]:
    labels = {"origin": "THE NARRATOR'S ACCOUNT",
              "villain": "THE ACCOUNT OF THE PERSON WHO DID IT",
              "bystander": "THE ACCOUNT OF THE ONE WHO WATCHED"}
    wanted = [k for k in _TITLE_ACCOUNTS if k in texts]
    duties = []
    if "origin" in texts:
        _ln = str(((arch or {}).get("title_note")) or "").strip()
        if _ln:
            # This shape's hook IS the disproportion, so the house duty to withhold
            # the outcome would erase the only reason to stop scrolling. Replaced,
            # not appended, so the writer is never handed both orders at once.
            duties.append("- " + _ln)
        else:
            duties.append(
                "- The narrator's title states the wrong that started it AND how it "
                "ended, in that order: the wrong first, what it cost them last, so it "
                "answers the offender's title line for line. Name the vindication in "
                "plain words: who was made to answer, what came back, what it cost them. "
                "A title that opens on the punishment has spent its one line before it "
                "has said what was done. The listener is meant to know the ending before "
                "they commit, so a title that only describes the fight is incomplete. Do "
                "not explain how the narrator got there, and do not stack outcomes - one "
                "consequence is the summary.")
    if "villain" in texts:
        duties.append(
            "- The title of the person who did it opens with the admission, plainly and "
            "in their own voice, then carries a hint of the excuse, and closes on what it "
            "cost them. The admission comes first and the excuse second, always, and the "
            "cost comes last - the licence gone, the job gone, the family that will not "
            "have them back - because the listener is meant to know how this ended for "
            "them too. Take the cost from what they say happened to them; never invent "
            "one. It has to read as regret for something they actually did - never as "
            "triumph, and never as a denial.")
    if "bystander" in texts:
        duties.append(
            "- The onlooker's title is what they saw from where they stood, in a light, "
            "careless, faintly amused tone - someone mentioning a thing they noticed, "
            "not someone outraged on another person's behalf. It is not their problem, "
            "and the title should sound like it."
            + (" This onlooker speaks for the rest of the watchers as well, so a plural "
               "title (\"we\", \"the rest of us\") is as good as a singular one - it "
               "still has to read as one person talking." if onlookers > 1 else ""))
    system = f"""You write the title card for a faceless first-person story channel. One \
set-up is told three times - by the narrator, by the person who did it, and by someone \
who watched - and each telling gets its own title.

{SAFETY}

{SPOKEN_ALOUD}

{VOICE}

{style_block(style_card)}

THE TITLE IS SPOKEN FIRST, so it is the opening line of the video:
- ONE sentence, repeated in your head before you commit to it. Under {TITLE_MAX_CHARS} \
characters and under {TITLE_MAX_WORDS} words.
- First person, the way the account itself speaks.
- A plain statement of what happened. No question marks, no exclamation marks, no \
commands, no second person, no comparisons, no hype. In the title this overrides \
the narration's rhetorical-question habit: a question is not a summary, and a \
title that asks the viewer something is rejected.
- Never label the account. The words for the three roles, the word for a point of view, \
and anything like "his side" are all banned from the title: the framing has to carry it.
- Use only facts that are already in the accounts. Invent nothing, and never reuse or \
paraphrase any wording from these instructions.

WHAT EACH TITLE HAS TO DO:
{chr(10).join(duties)}

Reply with ONE JSON object and nothing else - no prose, no markdown fence:
{{{"".join('"%s": {"title": "the line", "why": "one short reason"}, ' % k for k in wanted).rstrip(", ")}}}"""
    parts = []
    for key in wanted:
        parts.append("%s:\n%s" % (labels[key], texts[key]))
    user = ("These accounts share one set of events.\n\n" + "\n\n".join(parts)
            + "\n\nWrite the %d title(s)." % len(wanted))
    return system, user


def title_repair_prompts(titles: dict, issues: list) -> tuple[str, str]:
    system = ("You are a headline editor for a spoken first-person story channel. You fix "
              "exactly the problems you are given and change nothing else. Every title "
              "must stay a single sentence, first person, under 72 characters and 15 "
              "words, built only from facts already in the accounts - you invent no event, "
              "name or number, and an ending you add has to be one the accounts "
              "already state. You never add a comparison or a question. "
              "You never label which account a title belongs to.")
    lines = []
    for account, title in titles.items():
        if account in _TITLE_ACCOUNTS:
            lines.append("%s -> \"%s\"" % (account, title))
    user = ("The three titles and the account each belongs to:\n" + "\n".join(lines)
            + "\n\nFix ONLY these problems:\n"
            + "\n".join("- " + i for i in issues)
            + "\n\nReply with ONE JSON object and nothing else:\n"
              '{"origin": {"title": "..."}, "villain": {"title": "..."}, '
              '"bystander": {"title": "..."}}\n'
              "Include only the accounts listed above.")
    return system, user


def title_pass(gen, texts: dict, style_card: dict | None = None,
               verbose: bool = True, onlookers: int = 0,
               arch: dict | None = None,
               bible: dict | None = None) -> tuple[dict, dict, dict]:
    """Write the titles and correct them once against the audit.

    Returns (titles, audit, info). A rejected rewrite keeps the first draft rather
    than the attempted fix, same contract as the other repair passes here.
    """
    sys_p, usr_p = title_prompts(texts, style_card, onlookers, arch=arch)
    try:
        raw = gen.chat_json(sys_p, usr_p, tag="titles")
    except Exception as exc:
        # The three stories are already on disk by the time this runs, so a title
        # that cannot be written must never cost the family. Reported, not raised.
        return {}, {"accounts": 0, "violations": 0, "ok": False}, {
            "applied": False, "violations_before": 0, "issues": [],
            "reason": "title call failed: %s" % type(exc).__name__}
    titles = title_texts(raw)
    audit = _titles_audited(titles, texts, bible)
    info: dict = {"applied": False, "violations_before": title_shortfall(audit),
                  "issues": title_issues(audit) + _title_truth_lines(audit.get("truth"))}
    if not titles:
        info["reason"] = "no usable titles in the reply"
        return titles, audit, info
    if info["violations_before"] == 0:
        info["reason"] = "audit clean - no repair needed"
        return titles, audit, info

    sys_r, usr_r = title_repair_prompts(titles, info["issues"])
    try:
        fixed = title_texts(gen.chat_json(sys_r, usr_r, tag="titles:repair"))
    except Exception as exc:
        info["reason"] = "repair call failed: %s" % type(exc).__name__
        return titles, audit, info
    fixed = {k: v for k, v in fixed.items() if k in titles}
    after = _titles_audited(fixed, texts, bible)
    n_after = title_shortfall(after)
    info["violations_after"] = n_after
    if len(fixed) < len(titles):
        info["reason"] = "rewrite dropped an account"
    elif n_after >= info["violations_before"]:
        info["reason"] = ("rewrite did not reduce the problems (%d -> %d)"
                          % (info["violations_before"], n_after))
    else:
        info.update({"applied": True, "fixed": info["violations_before"] - n_after})
        if verbose:
            print("      \U0001f9f9 titles repair: problems %d -> %d"
                  % (info["violations_before"], n_after))
        return fixed, after, info
    if verbose:
        print("      \u21bb title repair rejected (%s) - keeping the first draft"
              % info["reason"])
    return titles, audit, info


def arch_for_folder(folder) -> dict | None:
    """Which shape a folder was forged on, from family.json or its own name.

    The title pass needs it, because a shape may carry a title_note. Read from the
    same two places premise_for_folder reads: the record the run writes, then the
    name, which is `<stamp>-<archetype>-<slug>`. Unknown shape, or no match, is None.
    """
    record = read_family_file(folder)
    key = str(((record.get("premise") or {}) if isinstance(record, dict) else {})
              .get("archetype") or "")
    if key not in ARCHETYPES:
        stem = re.sub(r"^\d{8}-\d{6}-", "", Path(folder).name)
        key = next((k for k in sorted(ARCHETYPES, key=len, reverse=True)
                    if stem == k or stem.startswith(k + "-")), "")
    return ARCHETYPES.get(key)


def folder_onlookers(folder) -> int:
    """How many people watched, read from the family's own bible (0 when unknown).

    Shared by --retitle and the dry-run brief dump so both are told the same thing.
    """
    bible = Path(folder) / "bible.json"
    if not bible.exists():
        return 0
    try:
        return int(bystander_scene(
            json.loads(bible.read_text(encoding="utf-8")))["onlookers"])
    except Exception:
        return 0


def read_title_file(path) -> dict:
    """The titles already on disk for a folder, or {} if there are none usable.

    A missing file and a half-written one are the same thing here: the caller is
    deciding whether what it holds is worth protecting, so an unreadable file
    protects nothing rather than blocking a re-title.
    """
    p = Path(path)
    if not p.exists():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}
    titles = raw.get("titles") if isinstance(raw, dict) else raw
    if not isinstance(titles, dict):
        return {}
    return {k: v for k, v in titles.items()
            if k in _TITLE_ACCOUNTS and isinstance(v, str) and v.strip()}


def retitle_guard(existing: dict, titles: dict, info: dict) -> str | None:
    """Why the new titles must NOT replace the ones already on disk, or None to allow.

    --retitle is the one pass that spends a call on a folder that may already hold
    good work, so the draft it protects is the titles.json in that folder - the same
    contract the prose passes keep, where a rewrite that does not improve on the
    draft is discarded rather than written. A call that failed, or a reply that came
    back without every account the folder already had, must therefore cost nothing.

    Deliberately NOT gated on the audit score: re-titling a family whose titles are
    already clean is a legitimate thing to want, so a complete set replaces a
    complete set even when the new one scores no better.
    """
    if not titles:
        return info.get("reason") or "no usable titles came back"
    lost = [k for k in _TITLE_ACCOUNTS if k in (existing or {}) and k not in titles]
    if lost:
        return "the reply left out the %s title(s)" % ", ".join(lost)
    return None


def retitle_family(gen, folder, style_card: dict | None = None,
                   verbose: bool = True) -> tuple[dict, dict, dict]:
    """Give an existing family its titles, without ever costing the ones it has.

    Returns (titles, audit, info); info["wrote"] says whether titles.json was
    replaced, and when it was not, info["reason"] says why and the file is untouched.
    """
    folder = Path(folder)
    texts = load_family_texts(folder)
    info: dict = {"wrote": False, "texts": sorted(texts)}
    if not texts:
        info["reason"] = ("no stories in %s (expected origin.md and the POV files)"
                          % folder)
        return {}, {}, info
    onlookers = folder_onlookers(folder)
    titles, audit, run_info = title_pass(gen, texts, style_card, verbose,
                                         onlookers=onlookers, arch=arch_for_folder(folder))
    info.update(run_info)
    tpath = folder / "titles.json"
    existing = read_title_file(tpath)
    info["had"] = sorted(existing)
    reason = retitle_guard(existing, titles, info)
    if reason:
        info["reason"] = reason
        return titles, audit, info
    _write(tpath, json.dumps({"titles": titles, "audit": audit, "pass": run_info},
                             indent=2, ensure_ascii=False))
    info["wrote"] = True
    return titles, audit, info


def remorse_shape(text: str, bible: dict | None = None) -> dict:
    """Where the admissions and the excuses actually sit in the account.

    remorse_stats() counts them; it cannot see order, and order is what a listener
    hears. A villain who admits everything in the first paragraph and then defends
    himself for five hundred words has written a defence with an apology stapled to
    the front. The intended spine is admission -> excuses -> admission, closing on
    the plainest admission they make, with the excuses gathered in between.
    """
    sentences = split_sentences(text)
    n = len(sentences)
    own_idx: list = []
    excuse_idx: list = []
    registers: list = []
    # The act-admissions the family's own bible proves. Empty without a bible, so an
    # untagged call (and every older test) behaves exactly as before.
    act_idx = set(act_admission_indices(sentences, villain_act_vocab(bible)))
    for i, s in enumerate(sentences):
        if any(re.search(p, s, re.I) for p in _DENY_PATTERNS):
            continue
        if ((any(re.search(p, s, re.I) for p in _ADMIT_PATTERNS)
             or i in act_idx)
                and not _ERASER_RE.search(s)):
            own_idx.append(i)
        matched = excuse_registers(s)
        if matched:
            excuse_idx.append(i)
            registers.extend(matched)
        elif justify_sentence(s):
            excuse_idx.append(i)
    # Opening means the first tenth of the account, but never fewer than three
    # sentences; closing means the last sixth, never fewer than two - so a short
    # account is judged on where its admissions really fall, not on a fraction that
    # rounds to nothing.
    head = max(3, int(round(n * 0.12)))
    tail = max(2, int(round(n * 0.15)))
    first_own = own_idx[0] if own_idx else None
    last_own = own_idx[-1] if own_idx else None
    inside = 0.0
    if excuse_idx and first_own is not None and last_own is not None and excuse_idx:
        between = sum(1 for i in excuse_idx if first_own < i < last_own)
        inside = round(between / float(len(excuse_idx)), 2)
    names = sorted(set(registers))
    # A closing admission that carries an eraser is the defect this whole section
    # exists to catch, arriving last: "...but I also carry the knowledge that I
    # crossed a line." The audience hears the excuse and the admission dies in the
    # same breath, so it is recorded separately from whether an admission is near.
    last = sentences[-1] if sentences else ""
    ends_defused = bool(any(re.search(p, last, re.I) for p in _ADMIT_PATTERNS)
                        and _ERASER_RE.search(last))
    # An admission two sentences from the end is not an ending. Measured on a 20b
    # family that scored "closes on an admission" while its actual last line was
    # "I did what I had to do." - an excuse, which is what the listener walks away
    # with. Mutually exclusive with ends_defused so one bad closing line is one fault.
    ends_on_excuse = bool(
        last and not ends_defused
        and not any(re.search(p, last, re.I) for p in _ADMIT_PATTERNS)
        and _is_excuse_sentence(last))
    return {
        "shape_n": n,
        "shape_ends_defused": ends_defused,
        "shape_ends_on_excuse": ends_on_excuse,
        "shape_opens_on_admission": bool(own_idx) and first_own < head,
        "shape_closes_on_admission": bool(own_idx) and last_own >= n - tail,
        "shape_excuses_before_admission": sum(
            1 for i in excuse_idx if first_own is not None and i < first_own),
        "shape_excuse_inside_frac": inside,
        "shape_registers": len(names),
        "shape_register_names": names,
        "shape_own_positions": own_idx[:8],
    }


def remorse_shape_penalty(a: dict) -> int:
    """The spine's failures as a count. A dict built before this check existed has no
    shape keys and scores 0, so an older manifest cannot be silently penalised."""
    if "shape_opens_on_admission" not in a:
        return 0
    penalty = 0
    if not a.get("shape_opens_on_admission"):
        penalty += 1
    if not a.get("shape_closes_on_admission"):
        penalty += 1
    if a.get("shape_excuses_before_admission"):
        penalty += 1
    if a.get("shape_registers", 0) < 2:
        penalty += 1
    if a.get("shape_ends_defused"):
        penalty += 1
    if a.get("shape_ends_on_excuse"):
        penalty += 1
    return penalty


def remorse_shape_issues(a: dict) -> list:
    """The spine's failures, phrased as edits. Shared by repair_brief() and
    remorse_issues() so both passes are told the same thing."""
    issues = []
    if not a.get("shape_opens_on_admission"):
        issues.append("The account does not open by admitting: its first admission "
                      "arrives too late, so it reads as a defence. Name what they did "
                      "and that it was wrong in the first two or three sentences.")
    if not a.get("shape_closes_on_admission"):
        issues.append("The account ends on an excuse, not an admission. Its last "
                      "admission sits too early. Close it on one last, plainly stated "
                      "admission of what they did, built only from facts already here.")
    if a.get("shape_excuses_before_admission"):
        issues.append("%d sentence(s) excuse the act before the account has admitted "
                      "it. Move the admission ahead of them."
                      % a["shape_excuses_before_admission"])
    if a.get("shape_registers", 0) < 2:
        issues.append("Every excuse is the same kind. The account needs at least two "
                      "different ones - not being understood, taking the high road, "
                      "anyone would have done the same, they had earned it, or showing "
                      "them who holds the power.")
    if a.get("shape_ends_defused"):
        issues.append("The last sentence admits something and takes it back with a "
                      "\"but\". The closing admission has to stand on its own: split "
                      "the sentence, end on the admission, and move the excuse earlier.")
    if a.get("shape_ends_on_excuse"):
        issues.append("The account's LAST sentence is an excuse, so the thing the "
                      "listener is left with is the defence. It has to end on an "
                      "admission - the plainest statement of what they did - with the "
                      "excuse moved earlier.")
    return issues


# One owned admission per two excuses. Below that the account reads as a defence.
REMORSE_EXCUSE_RATIO = 2


def remorse_stats(text: str, bible: dict | None = None) -> dict:
    """Count owned admissions vs excuses in a villain account.

    A sentence that contains an admission AND an eraser ("...but I also felt...") is
    counted as DEFUSED, not owned, because it retracts the admission inside itself.
    That distinction is the whole point: the first family scored 8/10 from the model's
    own critic while being 1 admission to 12 excuses.
    """
    sentences = split_sentences(text)
    own: list = []
    justify: list = []
    defused: list = []
    denied: list = []
    act_idx = set(act_admission_indices(sentences, villain_act_vocab(bible)))
    for i, s in enumerate(sentences):
        if any(re.search(p, s, re.I) for p in _DENY_PATTERNS):
            denied.append(s)
        if any(re.search(p, s, re.I) for p in _ADMIT_PATTERNS) or i in act_idx:
            if _ERASER_RE.search(s):
                defused.append(s)
            else:
                own.append(s)
        if justify_sentence(s):
            justify.append(s)
    n = len(sentences) or 1
    excess = max(0, len(justify) - REMORSE_EXCUSE_RATIO * len(own))
    shape = remorse_shape(text, bible)
    return {
        **shape,
        "own_sentences": len(own),
        "justify_sentences": len(justify),
        "defused_own_sentences": len(defused),
        "guilt_denial_sentences": len(denied),
        "excess_excuses": excess,
        "own_pct": round(len(own) / n * 100, 1),
        "own_examples": own[:3],
        "defused_examples": defused[:3],
        "guilt_denial_examples": denied[:3],
    }


# ---------------------------------------------------------------------------
# one onlooker or several
# ---------------------------------------------------------------------------
# The roster in the bible decides this, and it is the difference between "I saw it
# and said nothing" and "we saw it and said nothing", so it is counted rather than
# left to the writer's mood.
#
# One list, two meanings: a group account needs at least one of these, and a solo
# account must have none, because there is nobody else on the roster to speak for.
# Deliberately narrow - "both of us" and "our shift" are legal in a solo account,
# where they can only mean the narrator and the victim.
_ONLOOKER_GROUP_CUES = (
    r"\bthe rest of us\b", r"\bnone of us\b", r"\bmost of us\b", r"\bsome of us\b",
    r"\ball of us\b", r"\bme and the (others|rest)\b", r"\bthe (others|rest) and i\b",
    r"\bwe were all there\b",
    r"\bwe (all )?(?:saw|watched|witnessed|heard|knew|kept|stood|sat|stayed|said|"
    r"did|looked|laughed|let|took|mentioned|never)\b",
)

# Two cues, not one. Measured across 29 onlooker accounts: none spoke for its group,
# while 19 of the 28 plural words in them belonged to somebody else's quoted dialogue.
# A single plural is what a solo draft produces by accident.
ONLOOKER_GROUP_MIN_CUES = 2


def onlooker_shape_stats(text: str, scene: dict | None) -> dict:
    """Whether the account is told for one onlooker or for several."""
    body = text or ""
    hits: list = []
    for p in _ONLOOKER_GROUP_CUES:
        m = re.search(p, body, re.I)
        if m:
            hit = " ".join(m.group(0).lower().split())
            if hit not in hits:
                hits.append(hit)
    n = int((scene or {}).get("onlookers") or 0)
    return {
        "onlookers": n,
        "onlooker_mode": "group" if n > 1 else ("solo" if n == 1 else ""),
        "onlooker_lead": (scene or {}).get("lead"),
        "onlooker_group_cues": len(hits),
        "onlooker_group_examples": hits[:4],
    }


def onlooker_shape_penalty(a: dict) -> int:
    """What the account owes its roster and does not pay."""
    mode = a.get("onlooker_mode")
    if mode == "group":
        return 0 if (a.get("onlooker_group_cues") or 0) >= ONLOOKER_GROUP_MIN_CUES else 1
    if mode == "solo":
        return 1 if a.get("onlooker_group_cues") else 0
    return 0


def onlooker_shape_issues(a: dict) -> list:
    """The casting failures, phrased as edits. Shared by repair_brief()."""
    mode = a.get("onlooker_mode")
    if mode == "group" and (a.get("onlooker_group_cues") or 0) < ONLOOKER_GROUP_MIN_CUES:
        return ["The bible gives %d people who watched this, and the account speaks for "
                "%d of them. It needs at least %d phrase(s) that tell it for the group - "
                "\"me and the others\", \"we saw\", \"we watched\", \"we kept quiet\", "
                "\"none of us said anything\", \"the rest of us\" - with the earliest in "
                "the opening or the first beat, so the listener knows from the start that "
                "more than one person is talking. Quoting somebody else saying \"we\" does "
                "not count; the plural has to be this narrator's own. Use only what is "
                "already in this text."
                % (a.get("onlookers", 0), a.get("onlooker_group_cues") or 0,
                   ONLOOKER_GROUP_MIN_CUES)]
    if mode == "solo" and a.get("onlooker_group_cues"):
        return ["%d phrase(s) speak for people who are not in this story: %s. Only one "
                "person watched here, so every observation is theirs alone - \"I saw\", "
                "\"I said nothing\"."
                % (a["onlooker_group_cues"],
                   "; ".join(a.get("onlooker_group_examples") or []))]
    return []


# ---------------------------------------------------------------------------
# backstory: the life that was already running when the story starts
# ---------------------------------------------------------------------------
# Measured over the 31 origins on disk before this rule existed: 13 named a tenure or
# duration in the opening, 26 named the other person by relationship, and only 10 did
# both. "A little back story as the story begins" is therefore a real gap, and "a
# little" is the part that needs a number - the phrase is an invitation to write a
# biography, and this niche opens mid-action.
BACKSTORY_WINDOW_WORDS = 220      # how far in the grounding may appear
BACKSTORY_MAX_WORDS = 130         # how much of that window may be grounding
_BACKSTORY_WORDNUM = (r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|"
                      r"eleven|twelve|fifteen|twenty|thirty)")
_BACKSTORY_TENURE = re.compile("|".join((
    r"\bfor\s+(?:[\w-]+\s+){0,2}(?:years?|months?|decades?|weeks?)\b",
    r"\bsince\b", r"\bused to\b", r"\bback when\b",
    r"\b(?:all|my whole) life\b", r"\bgrew up\b",
    r"\bhad (?:been|worked|run|owned|kept|known)\b",
    r"\b%s\s+(?:years?|months?|decades?)\b" % _BACKSTORY_WORDNUM,
)), re.I)
_BACKSTORY_RELATION = re.compile("|".join((
    r"\b(?:mom|mum|mother|dad|father|husband|wife|brother|sister|son|daughter)\b",
    r"\b(?:boss|manager|supervisor|colleague|coworker|co-worker|employer)\b",
    r"\b(?:neighbo(?:u)?r|landlord|tenant|lodger|partner|fianc(?:e|ee)|roommate|"
    r"housemate|flatmate|roomie|houseshare|girlfriend|boyfriend|spouse|ex-wife|"
    r"ex-husband|best friend|childhood friend|stepbrother|stepsister|"
    r"stepfather|stepmother|in-?laws?)\b",
    r"\b(?:friend|contractor|dean|coach|teacher|uncle|aunt|cousin|warden|foreman)\b",
)), re.I)


def backstory_stats(text: str) -> dict:
    """What the narrator's account says about the life already running when it begins.

    Only the opening window is read, because the ask is a back story "as the story
    begins" - grounding that arrives in the middle is a different thing. Two signals
    are taken, both from facts rather than adjectives: a TENURE or duration ("for
    eleven years", "since I was nineteen", "had worked"), and a RELATIONSHIP or role
    ("my brother", "my foreman"). Brevity is the total words of the grounding
    sentences inside the window - a proxy, and documented as one: the honest
    alternative would be to detect where the injustice begins, which no regex can do.
    """
    opening, seen = [], 0
    for s in split_sentences(text or ""):
        if seen >= BACKSTORY_WINDOW_WORDS:
            break
        opening.append(s)
        seen += len(s.split())
    head = " ".join(opening)
    grounding = [s for s in opening if _BACKSTORY_TENURE.search(s)]
    words = sum(len(s.split()) for s in grounding)
    return {
        "backstory_window_words": seen,
        "backstory_sentences": len(grounding),
        "backstory_words": words,
        "backstory_tenure": bool(_BACKSTORY_TENURE.search(head)),
        "backstory_relationship": bool(_BACKSTORY_RELATION.search(head)),
        "backstory_examples": [" ".join(s.split())[:120] for s in grounding[:3]],
        "backstory_overlong": words > BACKSTORY_MAX_WORDS,
    }


def backstory_penalty(a: dict) -> int:
    """What the narrator's account owes before the injustice lands. 0 means it paid."""
    if not a.get("backstory_tenure") or not a.get("backstory_relationship"):
        return 1
    return 1 if a.get("backstory_overlong") else 0


def backstory_issues(a: dict) -> list:
    """The grounding failures, phrased as edits. Origin-only - see repair_brief()."""
    issues = []
    missing = []
    if not a.get("backstory_relationship"):
        missing.append("names who the other person is to the narrator")
    if not a.get("backstory_tenure"):
        missing.append("says how long that goes back")
    if missing:
        issues.append("The account opens with no back story: its first sentences "
                      "never %s. Ground the listener in the life that was already "
                      "running - 2-4 sentences from what this text already "
                      "establishes - and let the first wrong arrive inside them."
                      % " and never ".join(missing))
    if a.get("backstory_overlong"):
        issues.append("The back story runs %d words before the story starts. It is a "
                      "LITTLE: cut it to the two or three facts the injustice "
                      "actually destroys, and let the first wrong arrive inside "
                      "them." % (a.get("backstory_words") or 0))
    return issues


def audit_text(text: str, scene: dict | None = None,
               bible: dict | None = None) -> dict:
    lower = (text or "").lower()
    hits = {p: lower.count(p) for p in BANNED_STOCK if p in lower}
    sentences = split_sentences(text)
    words = len((text or "").split())
    similes = SIMILE_RE.findall(text or "")
    hyperbole = [p for p in HYPERBOLE if p in lower]
    advice = [p for p in ADVICE_SHAPES if p in lower]
    # Rhythm is recorded on every draft — not only inside the rhythm pass — so the
    # manifest shows what generation actually produced before any repair.
    # Date format is a house rule, not a style preference: "02/10" is read by the
    # narrator digit by digit, and the viewer hears "zero two ten". tts_clean
    # rewrites dates before synthesis (belt and suspenders), but counting them
    # here is how a draft that breaks the rule becomes visible in the report.
    machine_dates = re.findall(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b", text or "")
    rhythm = rhythm_stats(text)
    flow = flow_stats(text)
    filler = filler_stats(text)
    commentary = commentary_stats(text)
    remorse = remorse_stats(text, bible)
    onlookers = onlooker_shape_stats(text, scene)
    landing = closing_question_stats(text)
    backstory = backstory_stats(text)
    mech = mech_defects(text)
    stray = stray_opener_stats(text)
    return {
        "words": words,
        # Mechanical punctuation residue. Should be 0 on a finished
        # account: scrub_prose() runs at the write boundary.
        "mech_defects": mech["total"],
        "mech_quote_runs": mech["quote_runs"],
        "mech_doubled_terminators": mech["doubled_terminators"],
        "mech_doubled_stops": mech["doubled_stops"],
        # A full stop that cut a sentence in half, where the piece after it has
        # no verb of its own. The safe joiners cannot take it - see
        # stray_opener_stats() - so it is measured here and handed to the brief.
        "stray_openers": stray["stray_openers"],
        "stray_opener_examples": stray["stray_opener_examples"],
        # Dates a narrator would read digit by digit ("zero two ten").
        "machine_dates": len(machine_dates),
        "machine_date_examples": machine_dates[:4],
        "sentences": len(sentences),
        "avg_words_per_sentence": round(words / len(sentences), 1) if sentences else 0.0,
        "stock_phrase_hits": hits,
        "stock_phrase_total": sum(hits.values()),
        "banned_terms_present": sorted(hits),
        # Counted locally so a generous model score cannot hide them.
        "simile_total": len(similes),
        "simile_per_100_words": round(len(similes) / words * 100, 2) if words else 0.0,
        "simile_examples": [s.strip() for s in similes[:4]],
        "hyperbole_present": hyperbole,
        "advice_ending_present": advice,
        # How the account lands. Required of the narrator and the onlooker, exempt for
        # the villain - see _question_tagged / question_penalty. `repeat` is stamped
        # afterwards by stamp_questions(), because only the caller knows the ledger.
        "has_closing_question": landing["has_question"],
        "closing_question": landing["question"],
        "last_sentence": landing["last_sentence"],
        "closing_question_repeat": False,
        "closing_question_repeat_of": "",
        "median_words_per_sentence": rhythm["median"],
        "pct_sentences_over_hard": rhythm["pct_over_hard"],
        "longest_sentence": rhythm["longest"],
        # Momentum: filler/recap sentences, and how many carry a concrete anchor.
        "restated_sentences": flow["restated_sentences"],
        "restated_pct": flow["restated_pct"],
        "restated_examples": flow["restated_examples"],
        "anchored_pct": flow["anchored_pct"],
        "reaction_only_sentences": flow["reaction_only_sentences"],
        "reaction_only_examples": flow["reaction_only_examples"],
        # Filler: the room described instead of a story told. See filler_stats().
        "filler_sentences": filler["filler_sentences"],
        "filler_words": filler["filler_words"],
        "filler_pct": filler["filler_pct"],
        "filler_examples": filler["filler_examples"],
        # Commentary: a first-person opinion with nothing checkable in it. The half of
        # the padding problem filler_stats() cannot see. See commentary_stats().
        "commentary_sentences": commentary["commentary_sentences"],
        "commentary_pct": commentary["commentary_pct"],
        "commentary_examples": commentary["commentary_examples"],
        # Villain-only: owned admissions vs excuses. Recorded on every draft; only
        # the villain tag acts on it (see violation_count / repair_brief).
        "own_sentences": remorse["own_sentences"],
        "justify_sentences": remorse["justify_sentences"],
        "defused_own_sentences": remorse["defused_own_sentences"],
        "guilt_denial_sentences": remorse["guilt_denial_sentences"],
        "guilt_denial_examples": remorse["guilt_denial_examples"],
        "excess_excuses": remorse["excess_excuses"],
        "own_examples": remorse["own_examples"],
        "defused_examples": remorse["defused_examples"],
        "shape_opens_on_admission": remorse["shape_opens_on_admission"],
        "shape_closes_on_admission": remorse["shape_closes_on_admission"],
        "shape_excuses_before_admission":
            remorse["shape_excuses_before_admission"],
        "shape_excuse_inside_frac": remorse["shape_excuse_inside_frac"],
        "shape_registers": remorse["shape_registers"],
        "shape_register_names": remorse["shape_register_names"],
        "shape_ends_defused": remorse["shape_ends_defused"],
        "shape_ends_on_excuse": remorse["shape_ends_on_excuse"],
        # Bystander-only: one onlooker or several. Recorded on every draft; only the
        # bystander tag acts on it (see violation_count / repair_brief).
        "onlookers": onlookers["onlookers"],
        "onlooker_mode": onlookers["onlooker_mode"],
        "onlooker_lead": onlookers["onlooker_lead"],
        "onlooker_group_cues": onlookers["onlooker_group_cues"],
        "onlooker_group_examples": onlookers["onlooker_group_examples"],
        # Origin-only: the grounding the narrator's account opens on. Recorded on
        # every draft; only the origin tag acts on it (see violation_count).
        "backstory_window_words": backstory["backstory_window_words"],
        "backstory_sentences": backstory["backstory_sentences"],
        "backstory_words": backstory["backstory_words"],
        "backstory_tenure": backstory["backstory_tenure"],
        "backstory_relationship": backstory["backstory_relationship"],
        "backstory_examples": backstory["backstory_examples"],
        "backstory_overlong": backstory["backstory_overlong"],
    }


# ---------------------------------------------------------------------------
# family overlap: rule 4.5.7 - one family may not tell one story twice
# ---------------------------------------------------------------------------
# Section 4.1 of the shape says a family shares its facts and never its wording.
# Until this existed that rule was prose. `overlap()` in forge_tiktok.py compares an
# account against OTHER VIDEOS, so it could never make the one comparison the family
# rules are actually about - the narrator's account against the one written from his
# own text.
#
# Measured on the 55 families already on disk when this was written: 43 carried
# sibling wording and the worst single passage was hundreds of words reproduced
# verbatim from the narrator's account inside the offender's - one villain_pov.md on
# disk is 82% the same sequence of words as its own sibling. None of that was visible
# by reading a folder, and nothing reported it.
#
# The threshold is the spec's, not a new one: six words, the same run length the
# cross-episode check uses. One filter is added, because the spec also says the
# anchors are shared ON PURPOSE - a run carrying three or more numbers, prices or
# proper names is a fact both accounts are meant to agree on, not a borrowed sentence.
# Without that filter every correct family would be flagged for naming the same date
# twice. A capital letter at the start of a sentence is not a name, so the tokeniser
# carries that flag with each word.
FAMILY_OVERLAP_N = 6        # the spec's six-word run
FAMILY_ANCHOR_MAX = 3       # anchors this dense = a shared fact, not borrowed wording
FAMILY_ACCOUNTS = ("origin", "villain_pov", "bystander_pov")

_WORDISH = re.compile(r"[A-Za-z0-9$']+")


@lru_cache(maxsize=64)
def _family_token_tuple(text: str) -> tuple:
    """(word, is-sentence-initial) pairs; title line dropped, curly quotes folded.

    Cached per account text because a family is tokenised for its six-word runs and
    again for its words, and a corpus audit would otherwise do that four times over.
    The pairs are immutable in practice - every reader only looks at them.

    The sentence-initial flag used to be decided by slicing the whole prefix and
    rstripping it, once per word: on a 4,000-character account that is quadratic and was
    a third of the audit. Looking back from the word for the first non-space character
    decides the same thing in the length of the gap.
    """
    body = re.sub(r"^#.*$", "", text or "", flags=re.M)
    body = body.replace("\u2019", "'").replace("\u2018", "'")
    out = []
    for m in _WORDISH.finditer(body):
        k = m.start() - 1
        while k >= 0 and body[k].isspace():
            k -= 1
        initial = k < 0 or body[k] in ".!?:\"-\u2014"
        out.append((m.group(0), initial))
    return tuple(out)


def _family_tokens(text: str) -> list:
    """(word, is-sentence-initial) pairs; title line dropped, curly quotes folded."""
    return list(_family_token_tuple(text or ""))


def _family_words(text: str) -> list:
    """The account's words, in order."""
    return [w for w, _i in _family_token_tuple(text or "")]


def _family_runs(text: str, n: int = FAMILY_OVERLAP_N) -> dict:
    """{normalised n-word run: the run's tokens as written} for one account."""
    toks = _family_token_tuple(text or "")
    low = [w.lower() for w, _i in toks]
    runs: dict = {}
    for i in range(len(low) - n + 1):
        runs.setdefault(" ".join(low[i:i + n]), toks[i:i + n])
    return runs


def _anchor_count(tokens: list) -> int:
    """How many words in a run are a name, a price, a date or a number."""
    n = 0
    for w, initial in tokens:
        if any(ch.isdigit() for ch in w):
            n += 1
        elif not initial and w[:1].isupper() and w[1:2].islower():
            n += 1
    return n


def _longest_shared(a_words: list, b_words: list) -> tuple:
    """(length in words, the passage) of the longest run two accounts share.

    Reported apart from the six-word count because the two answer different
    questions: the count says how often a family borrowed, the longest passage says
    how much of the story crossed over in one piece. A copied paragraph is one
    finding, not one finding per shingle.

    The answer is the same one the full table gave, reached without filling the table.
    A cell only ever grows from the diagonal before it, and a run can only start where
    two words match and the words before them do not - so the work is the matching
    positions, not the 276,000 cells of a 558x495 table. On real accounts that is a few
    thousand positions instead of a quarter of a million, and the whole corpus audit goes
    from eight seconds to about one.

    Ties are broken exactly as the table broke them: the longest run wins, and among
    equals the one that ENDS earliest in the first account, then earliest in the second,
    because that is the order the table filled in and the first best it kept.
    """
    if not a_words or not b_words:
        return 0, ""
    a_low = [w.lower() for w in a_words]
    b_low = [w.lower() for w in b_words]
    where = {}
    for j, word in enumerate(b_low):
        where.setdefault(word, []).append(j)
    if not any(word in where for word in a_low):
        return 0, ""                       # a shared run needs a shared word to stand on

    best = (0, 0, 0)                        # length, end index in a, end index in b
    for i, ai in enumerate(a_low):
        spots = where.get(ai)
        if not spots:
            continue
        for j in spots:
            # Only start where the diagonal does: otherwise this cell is the middle of
            # a run already counted from its first word.
            if i and j and a_low[i - 1] == b_low[j - 1]:
                continue
            run = 1
            while (i + run < len(a_low) and j + run < len(b_low)
                   and a_low[i + run] == b_low[j + run]):
                run += 1
            end_i, end_j = i + run, j + run      # 1-based, as the table numbered them
            if run > best[0] or (run == best[0] and (end_i, end_j) < (best[1], best[2])):
                best = (run, end_i, end_j)
    n, i, _j = best
    return n, " ".join(a_words[i - n:i]) if n else ""


def family_overlap(texts: dict, n: int = FAMILY_OVERLAP_N,
                   anchor_max: int = FAMILY_ANCHOR_MAX) -> dict:
    """Rule 4.5.7, measured: what the accounts of ONE family share in wording.

    Only siblings are compared, in family order, so a pair's key is stable
    ("origin~villain_pov"). A run is dropped when three or more of its words are
    anchors - see the note above the section. `ok` is the whole verdict: a family
    with one uncounted run has told the same story twice, and nothing later can make
    that untrue except rewriting the words.
    """
    names = [a for a in FAMILY_ACCOUNTS if (texts.get(a) or "").strip()]
    names += [a for a in texts
              if a not in FAMILY_ACCOUNTS and (texts.get(a) or "").strip()]
    pairs: dict = {}
    runs: list = []
    longest = {"pair": "", "words": 0, "run": ""}
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            ra, rb = _family_runs(texts[a], n), _family_runs(texts[b], n)
            shared = []
            for run in sorted(ra.keys() & rb.keys()):
                if max(_anchor_count(ra[run]), _anchor_count(rb[run])) >= anchor_max:
                    continue          # a fact both accounts are meant to agree on
                shared.append(run)
            pairs["%s~%s" % (a, b)] = shared
            runs.extend(shared)
            _ln, _lr = _longest_shared(_family_words(texts[a]),
                                       _family_words(texts[b]))
            if _ln > longest["words"]:
                longest = {"pair": "%s~%s" % (a, b), "words": _ln, "run": _lr}
    total = sum(len(v) for v in pairs.values())
    return {"n": n, "pairs": pairs, "total": total, "ok": total == 0,
            "runs": sorted(set(runs)), "longest": longest, "accounts": names}


def family_overlap_brief(ov: dict, limit: int = 4) -> list:
    """The verdict as lines a run report can print."""
    if not ov or ov.get("ok"):
        return []
    lines = []
    for pair, shared in (ov.get("pairs") or {}).items():
        if not shared:
            continue
        lines.append("%s share %d six-word run(s): %s"
                     % (pair.replace("~", " and "), len(shared),
                        "; ".join('"%s"' % r for r in shared[:limit])))
    _lg = ov.get("longest") or {}
    if _lg.get("words"):
        lines.append("longest shared passage: %d words (%s) - \"%s\""
                     % (_lg["words"], (_lg.get("pair") or "").replace("~", " / "),
                        (_lg.get("run") or "")[:120]))
    return lines


def family_overlap_prompts(text: str, account: str, borrowed: list) -> tuple:
    """One rewrite brief: keep the facts, replace the words that were borrowed."""
    listed = "\n".join('- "%s"' % r for r in borrowed[:24])
    system = (
        "You are the line editor on a family of first-person spoken accounts. Each "
        "account is its own video, and they SHARE FACTS ON PURPOSE - the same "
        "trigger, the same room, the same consequences. They never share wording. "
        "When two accounts use the same six words in a row, the family has told one "
        "story twice and the second video is a rewrite of the first.\n\n"
        "Your job is to rewrite ONLY the passages that reproduce another account's "
        "wording, in this account's own voice.\n"
        "- Keep every fact, name, number, date, price and quoted line exactly as it is.\n"
        "- Keep the order of events and the ending.\n"
        "- Do not delete a beat to solve it. Say the same thing differently.\n"
        "- Leave every sentence that is not implicated exactly as written.\n"
        "- Return the full account only: no preamble, no headings, no notes.\n\n"
        + SENTENCE_LAW)
    user = ("The passages below appear WORD FOR WORD in another account of this same "
            "family. They are this account borrowing, not a coincidence - six words "
            "in a row is not a phrase two people reach for independently.\n\n"
            "BORROWED (%d):\n%s\n\n"
            "Rewrite those passages in this account's own voice. The account is the "
            "%s's.\n\nACCOUNT:\n%s"
            % (len(borrowed), listed, account.replace("_", " "), text))
    return system, user


def family_overlap_pass(gen, texts: dict, verbose: bool = True) -> tuple:
    """Measure one family's siblings, rewrite what was borrowed, measure again.

    Only a FOLLOW-UP account is ever rewritten - the narrator's is the account the
    others derive from, so moving it would move the approved text. At most one call
    per follow-up account, and a rewrite is kept only when it reduces the number of
    borrowed runs: the same rule every other pass uses.
    """
    order = [a for a in FAMILY_ACCOUNTS if (texts.get(a) or "").strip()]
    ov = family_overlap(texts)
    info: dict = {"applied": False, "before": ov["total"], "after": ov["total"],
                  "ok": ov["ok"],
                  "pairs": {k: len(v) for k, v in ov["pairs"].items()},
                  "longest": ov.get("longest") or {}, "runs": ov["runs"][:8],
                  "repaired": {}}
    if ov["ok"]:
        if verbose:
            print("      \U0001f46f family overlap: 0 six-word run(s) shared "
                  "- rule 4.5.7 met")
        return texts, info

    for i, acct in enumerate(order[1:], 1):
        borrowed: list = []
        for earlier in order[:i]:
            borrowed.extend(ov["pairs"].get("%s~%s" % (earlier, acct), []))
        borrowed = sorted(set(borrowed))
        if not borrowed:
            continue
        system, user = family_overlap_prompts(texts[acct], acct, borrowed)
        candidate = gen.chat(system, user, max_tokens=2600,
                             tag="%s:overlap" % acct)
        if not (candidate or "").strip():
            info["repaired"][acct] = {"before": len(borrowed), "after": None,
                                      "reason": "empty rewrite"}
            continue
        trial = dict(texts)
        trial[acct] = candidate
        after = family_overlap(trial)["total"]
        if after < ov["total"]:
            info["repaired"][acct] = {"before": len(borrowed), "after": after}
            texts = trial
            ov = family_overlap(texts)
            if verbose:
                print("      \u2702\ufe0f  %s rewritten: family overlap %d -> %d run(s)"
                      % (acct, info["before"], ov["total"]))
        else:
            info["repaired"][acct] = {"before": len(borrowed), "after": after,
                                      "reason": "rewrite did not reduce the overlap"}

    info["after"] = ov["total"]
    info["ok"] = ov["ok"]
    info["applied"] = any(v.get("after") is not None for v in info["repaired"].values())
    info["pairs"] = {k: len(v) for k, v in ov["pairs"].items()}
    info["longest"] = ov.get("longest") or {}
    info["runs"] = ov["runs"][:8]
    if verbose:
        for line in family_overlap_brief(ov):
            print("      \U0001f6a9 " + line)
        if ov["ok"]:
            print("      \u2705 family overlap: rule 4.5.7 now met")
    return texts, info


# ---------------------------------------------------------------------------
# continuity: does a follow-up account claim the narrator's life?
# ---------------------------------------------------------------------------
# WHY THIS EXISTS. Rule 4.5.7 compares the accounts' WORDING; nothing compared their
# FACTS. The first rebuilt family (2026-10-23) passed every local rule with two
# accounts that disagree about who lived the story: the offender's account had him
# fired from Willow Grove, paying the narrator's $1,200 rent and worrying about the
# narrator's sister, because the lengthening rewrite pulled the other account's
# details in to fill space. Every sentence was grammatical, in band and unborrowed.
#
# This is a model check on purpose. A local one cannot do it: the facts that matter
# are "whose job is this" and "who dropped the microphone", and no regex knows. What
# CAN be done locally is refusing to trust the reply - every quote it returns is
# located in the account it claims to come from, character for character, and a quote
# that is not there is reported as dropped rather than counted. That is the same
# discipline arc_report() uses on the critic's quotes.
#
# Cost: one call per follow-up account, ~3k tokens. It runs on the shipped text, after
# the length guard has finished, so it measures what the video would actually say.
CONTINUITY_MAX = 0          # contradictions a family may ship with
# One clean reading is a sample, not a measurement. On 2026-10-24 the same untouched
# draft was audited three times and flagged 5, then 3, then 7 contradictions, so a
# single "nothing found" is the luck of the draw and a single count is a sample of a
# count. A family is only called clean when this many audits of the same text agree,
# and a rewrite that a second audit calls clean is confirmed the same way. A DIRTY
# reading is never confirmed: one contradiction is enough to act on.
CONTINUITY_CONFIRM = 2

CONTINUITY_SYSTEM = (
    "You are comparing two first-person accounts of the SAME set of events, told by "
    "two different people. In ACCOUNT A the word \"I\" is the narrator. In ACCOUNT B "
    "the word \"I\" is a different person: the one A says did the wrong.\n\n"
    "The fault to find: an event that ACCOUNT A narrates as happening to its own "
    "\"I\", narrated in ACCOUNT B as happening to its own \"I\" as well. Both cannot be "
    "true, because A has already said whose event it was. The termination letter, the "
    "landlord's notice, the call from a sister, the livestream of shaking hands, the "
    "person who was fired - each belongs to exactly one person in this family.\n\n"
    "The theft is OWNERSHIP, not knowledge. B was in the room, so B may say what it "
    "watched A do; what B may not say is that it happened to B, or that B did it.\n\n"
    "Method: walk ACCOUNT B ONE SENTENCE AT A TIME, from its first sentence to its "
    "last, and for each one ask \"does A tell this same event, and to whom?\". If A "
    "tells it, and A gives it to its own narrator or to a third person, quote B's "
    "sentence and name the person A gives it to.\n\n"
    "Report EVERY sentence that fails that test, not the clearest few. These accounts "
    "are written by copying, so the thefts arrive in runs: finding two in the first "
    "paragraph is the reason to keep reading, not a reason to stop. A list of one for "
    "an account that has taken four things is a failed audit. One entry per sentence, "
    "in the order the sentences appear in B, and keep each \"why\" to a few words so "
    "the whole list fits.\n\n"
    "Do NOT report:\n"
    "- the shared trigger and the shared aftermath both accounts are supposed to have "
    "(the laugh, the toast, the will, the inheritance ruling) - that is the premise;\n"
    "- anything ACCOUNT A says B's own name did. That is B's own life, however bad it \n"
    "sounds.\n"
    "- ACCOUNT B reporting what A's narrator DID, from where B stood (\"I watched him "
    "sign it\", \"I heard the letter read out\", \"he walked past me\"). A witness "
    "account exists to retell A's act; if B had not seen it there would be no second "
    "account. Watching is not owning;\n"
    "- what everyone in the room shared - the hours the place ran on, the rule every "
    "person working there worked under, the row everybody heard;\n"
    "- a sentence where B DENIES doing something (\"I never read his email\", \"I "
    "didn't touch it\"). A denial refuses a claim; it does not make one;\n"
    "- differences of opinion, blame, tone or interpretation;\n"
    "- B's own life that A never mentions.\n\n"
    "Quote B's sentence EXACTLY, character for character. If B takes nothing from A's "
    "narrator or from a third person, return an empty list.\n\n"
    'Reply with ONE JSON object: {"contradictions": [{"quote": "...", "why": "..."}]}'
)

_CONTINUITY_ROLE = {
    "villain_pov": "the person ACCOUNT A says did the wrong (an offender's own account)",
    "bystander_pov": "a witness in the room who is not the narrator and not the person "
                     "A blames",
}


def continuity_prompts(canon_text: str, canon: str, acct: str,
                       acct_text: str) -> tuple:
    """One comparison brief: does B own something that belongs to a third person?"""
    role = _CONTINUITY_ROLE.get(acct, "another person who was there")
    user = ("ACCOUNT A - the narrator's account, canonical:\n\n%s\n\n"
            "ACCOUNT B - %s:\n\n%s\n\n"
            "List EVERY sentence in ACCOUNT B that claims, as B's own, something "
            "ACCOUNT A gives to a third person. Go through B sentence by sentence and "
            "do not stop at the first few: quote each one exactly, in the order it "
            "appears, and name that third person in \"why\". A complete list matters "
            "more than a short one. Empty list if there are none."
            % (canon_text, role, acct_text))
    return CONTINUITY_SYSTEM, user


def continuity_brief(res: dict, limit: int = 4) -> list:
    """The verdict as lines a run report can print."""
    lines: list = []
    for acct, v in (res.get("accounts") or {}).items():
        if v.get("ok"):
            continue
        found = v.get("contradictions") or []
        for item in found[:limit]:
            lines.append("%s: \"%s\" - %s"
                         % (acct, (item.get("quote") or "")[:90],
                            (item.get("why") or "")[:120]))
        # The cap is for readability, not for honesty: a live run on 2026-10-24 printed
        # four lines for a draft the audit had flagged seven times, and the count in the
        # report disagreed with the count on the console. Say how many are not shown.
        if len(found) > limit:
            lines.append("%s: ... and %d more contradiction(s) not printed"
                         % (acct, len(found) - limit))
        if v.get("unverified"):
            lines.append("%s: %d returned quote(s) are not in the account and were "
                         "dropped" % (acct, len(v["unverified"])))
    return lines


# ---------------------------------------------------------------------------
# ownership: the count that needs no model
# ---------------------------------------------------------------------------
# Every audit above is a model reading a text, and a reading is a sample: on 2026-10-24
# the SAME untouched draft came back 5, then 3, then 7, and on 2026-10-25 a shipped
# family was flagged on three of its own sentences while the verdict beside it said
# `ok: true`. A number that moves on unchanged text cannot be repaired "to zero" -
# there is no zero to reach, and every round is chasing a different sample.
#
# This is the part that cannot move. A family is written by COPYING, so a theft that
# was planted - or that a rewrite failed to give back - is still in the text word for
# word. Counting those copies is exact, repeatable and free: the same accounts always
# give the same number, on any day, with no key, no call and no sampling. That is what
# a fixture is planted against and what a repair is measured to zero on.
# Why eight, measured on the 48 families in forge_samples/ on 2026-10-25: at five words
# the count flagged 11 families and 20 sentences, including "I handed her the folder."
# and "The parents turned to me." - five-word sentences a second writer lands on by
# accident. At eight words it flagged three sentences in three families, and each one
# reads like real borrowing ("Sofia whispered, 'I can't believe you'd do that for me,'
# as she signed the lease paperwork"). Eight is where a verbatim match stops being
# coincidence, so that is the line: an exact eight-word match that speaks as A is a
# copy, and a copy is a fact about the text rather than a sample of an opinion.
CONTINUITY_OWN_MIN_WORDS = 8

_OWN_PERSON_RE = re.compile(
    r"\b(?:i|i'm|i've|i'd|i'll|me|my|mine|myself|we|we're|we've|us|our|ours)\b",
    re.I)


def _ownership_norm(s: str) -> str:
    """A sentence as it was copied: case, quoting and spacing set aside."""
    t = re.sub(r"\s+", " ", (s or "").strip()).lower()
    while t and t[-1] in " .!?\u2026\"'":
        t = t[:-1]
    while t and t[0] in "\"'([":
        t = t[1:]
    return t


def continuity_narrator_sentences(text: str,
                                  min_words: int = CONTINUITY_OWN_MIN_WORDS) -> list:
    """A's sentences that speak as A - the only ones A's narrator can own.

    A sentence with no first person in it belongs to nobody at that event: "The room
    went quiet" can be said by every account that was there, and borrowed WORDING is
    rule 4.5.7's job, not a theft of a life. Counting only A's own "I" is what makes
    this a count of thefts instead of a count of overlap.
    """
    out: list = []
    floor = max(1, int(min_words or 1))
    for sent in split_sentences(text or ""):
        body = sent.strip()
        if not body or len(body.split()) < floor:
            continue
        if _OWN_PERSON_RE.search(body):
            out.append(body)
    return out


def continuity_shared_closer(texts: dict, canon: str = "origin") -> str:
    """The family's ONE closing question - the line both accounts are required to say.

    Rule 4.4: the closing question belongs to the account that has no answer, and in a
    two-account family that is neither of them, so the family puts one question to the
    viewer and BOTH accounts close on it. Counted as a theft, that line is a copy the
    repair can never give back: the brief tells the rewrite to keep the ending, house
    law refuses an account that loses its question, and the sentence it is asked to
    return is the one both accounts must keep. So it is the family's line rather than
    the narrator's, and the count skips it.

    Only a question can be shared this way, and only the narrator's OWN last sentence
    can name it - a flat close (the rant shape exempts the narrator from the question)
    shares nothing, and a question borrowed from the middle of A's account is still a
    theft. Live case, 2026-10-28: a shipped family was stuck at 1 forever on
    "What would you do if you were in my shoes?", the closer both of its accounts end on.
    """
    body = (texts.get(canon) or "").strip()
    if not body:
        return ""
    sents = [s.strip() for s in split_sentences(body) if s.strip()]
    if not sents or not sents[-1].endswith("?"):
        return ""
    return sents[-1]


def continuity_ownership(texts: dict, canon: str = "origin",
                         min_words: int = CONTINUITY_OWN_MIN_WORDS) -> dict:
    """How many narrator-only sentences each account still holds, word for word.

    Returns `{ok, total, distinct, narrator_owned, accounts}`, where each account lists
    the sentence it took and the line it took it in, and `ok` is `total == 0`. Zero is
    therefore a fact about the text, not an opinion about it: the same accounts always
    give the same number.

    The family's shared closing question is not a theft (see
    `continuity_shared_closer()`): it is exempt wherever an account puts it, and the
    number of times it was passed over is reported as `exempt` with the line itself as
    `shared_closer`, so the count can still be audited against the text.

    An embedded copy counts. A rewrite that keeps the borrowed sentence inside a longer
    one has still kept it, so the test is containment rather than equality; each
    sentence of the account is counted once however much of A it swallowed, because it
    is one sentence to give back.
    """
    body = (texts.get(canon) or "").strip()
    siblings = [a for a in ("villain_pov", "bystander_pov")
                if a != canon and (texts.get(a) or "").strip()]
    closer = continuity_shared_closer(texts, canon)
    closer_key = _ownership_norm(closer)
    out: dict = {"ok": True, "total": 0, "distinct": 0, "canon": canon,
                 "min_words": int(min_words), "narrator_owned": 0,
                 "accounts": {}, "skipped": "", "exempt": 0,
                 "shared_closer": closer}
    if not body or not siblings:
        out["skipped"] = "needs the narrator's account and one follow-up"
        return out
    owned = [(_ownership_norm(s), s)
             for s in continuity_narrator_sentences(body, min_words)]
    owned = [(k, s) for k, s in owned if k]
    out["narrator_owned"] = len(owned)
    taken: set = set()
    for acct in siblings:
        hits: list = []
        for sent in split_sentences(texts.get(acct) or ""):
            key = _ownership_norm(sent)
            if not key:
                continue
            for k, quote in owned:
                if k in key:
                    if closer_key and k == closer_key:
                        out["exempt"] += 1      # the family's own question, shared
                        break
                    hits.append({"quote": quote, "held": sent.strip()})
                    taken.add(k)
                    break
        out["accounts"][acct] = {"count": len(hits), "sentences": hits}
        out["total"] += len(hits)
    out["distinct"] = len(taken)
    out["ok"] = out["total"] == 0
    return out


def ownership_brief(own: dict, limit: int = 4) -> list:
    """The deterministic count as lines a run report can print."""
    lines: list = []
    for acct, v in (own.get("accounts") or {}).items():
        for hit in (v.get("sentences") or [])[:limit]:
            lines.append("%s: \"%s\" - a narrator-only sentence, held word for word"
                         % (acct, (hit.get("quote") or "")[:90]))
        if v.get("count", 0) > limit:
            lines.append("%s: ... and %d more copied sentence(s) not printed"
                         % (acct, v["count"] - limit))
    return lines


# ---------------------------------------------------------------------------
# claims: whether the same fact is still being said, not the same words
# ---------------------------------------------------------------------------
# The count above reads COPYING, and a rewrite that has been taught its lesson stops
# copying and starts paraphrasing: "I didn't get a paycheck for that month" comes back
# as "My paycheck was missing that month". Nothing is copied, so `continuity_ownership()`
# reads zero before and after, and the only judge left is a model whose reading of the
# SAME untouched text was 5, then 3, then 7 (2026-10-24). On 2026-10-30 that let a
# rewrite onto disk whose six substitutions left four of the narrator's losses in place,
# and the gate kept it: with the copies already at zero there was no number that could
# fall, so "gave the fact back" and "said it in softer words" were the same shape to
# every check the tool had.
#
# This is that number, and it needs no key. A CLAIM is the fact a sentence carries: the
# amounts and specific figures in it, the people it names, and its content words with
# their endings stripped. Two sentences make the same claim when the second carries A's
# figures and content, whatever order it puts them in and whatever verb it chooses - so
# a paraphrase is a claim still held, and giving the fact back drops the count by one.
#
# It reads what a sentence TOUCHES, not what it affirms: "my paycheck was missing" and
# "I got my paycheck" both touch the paycheck, so a rewrite that turns a loss into its
# opposite is still counted as a claim not given back. That is the safe direction for a
# gate - it can only refuse a rewrite, never wave one through on a word.
CONTINUITY_CLAIM_MIN_WORDS = 4      # shorter than this a sentence carries no fact

# Words that carry no fact on their own. A claim is made of what is left: the noun, the
# verb that owns it, and the number. Negations are here on purpose - see above.
_CLAIM_STOP = frozenset("""
    a an the and or but so if than that this these those there their there's then when
    while after before because as of on in at to for from with by about into onto over
    under out up down off again still just even only also very really too much many
    until till upon per plus via through during since whether else yet ever once
    more most less least own same other another such
    i me my mine myself we us our ours you your yours he him his she her hers they them
    it its what who whom whose which how why where all any some each every both few
    no not never none nothing nobody nowhere neither nor
    am is are was were be been being have has had having do does did doing done
    will would shall should can could may might must
    get got gotten getting make made making go went going come came coming put take took
    taken give gave given keep kept say says said tell told
    know knew known think thought feel felt remember remembered forget forgot seem seemed
    want wanted need needed guess suppose matter happen happened next day time timing
    didn doesn isn wasn weren aren don won couldn wouldn shouldn haven hasn hadn ain
    mustn shan
""".split())

# A capitalised word that is not a person or a place: the pronoun, a title, a noise the
# account starts with. "March" and "Priya" are NOT here - a date and a name are anchors.
_CLAIM_SKIP_NAMES = frozenset("""
    i am pm ok okay oh ah well yes yeah no mr mrs ms miss dr prof sir madam god jesus
    christ the a an my it he she they we you this that there what who why how
""".split())

# A short list of words this corpus uses for the same thing. The count reads stems, so
# "paycheck" and "wages" were two different facts and a rewrite that swapped one for the
# other walked through. Only the swaps a person would call the same fact are here, and
# only the ones this corpus actually uses: the money that did not arrive, what it is
# called, being put out of work, the warning on file, and the money held back up front.
#
# Merging two words is only ever half the evidence - every rule in `_claim_match()` still
# has to be satisfied on the rest of the sentence - so a bucket cannot convict a sentence
# on its own. "I missed the bus" and "I was unpaid that week" share the unpaid bucket and
# nothing else, and that stays two sentences about two different things.
_CLAIM_SYNONYMS = {
    # money that should have arrived and did not
    "miss": "unpaid", "unpaid": "unpaid", "owe": "unpaid", "owed": "unpaid",
    "due": "unpaid", "withheld": "unpaid", "withhold": "unpaid",
    "underpaid": "unpaid", "arrear": "unpaid", "dock": "unpaid",
    # what it is called when it does arrive
    "paycheck": "wages", "paychequ": "wages", "salary": "wages",
    "salari": "wages", "wag": "wages", "earn": "wages",
    # put out of work
    "fired": "dismiss", "fir": "dismiss", "sack": "dismiss",
    "dismiss": "dismiss", "terminat": "dismiss",
    # the warning on file
    "reprimand": "reprimand", "warn": "reprimand", "writeup": "reprimand",
    "disciplin": "reprimand",
    # money held back up front
    "deposit": "deposit", "bond": "deposit",
}
_CLAIM_SYNONYM_BUCKETS = frozenset(_CLAIM_SYNONYMS.values())

_CLAIM_NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
_CLAIM_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'-]*")
_CLAIM_SUFFIXES = ("ing", "ed", "es", "ly", "s")

# A span of quoted speech. Two accounts repeating the same quoted line are repeating a
# LINE, which is borrowed wording (rule 4.5.7) and not one of them claiming the other's
# life: on 2026-10-30 the nursing-home narrator's "I said, 'I'm owed $1,200 for three
# months.'" was read as a claim the onlooker still held, because the onlooker quotes the
# same figure. Reported speech without quotation marks is still a claim - "I told her I
# had worked from 8 to 5" is the account asserting the hours as its own.
_CLAIM_QUOTE_RE = re.compile(r"[\u201c\"][^\u201d\"]{4,}[\u201d\"]")

# The witness allowance of `continuity_witness_brief()`, as code: an onlooker whose
# sentence reports what it SAW of the narrator is doing the job its account exists for,
# so it is not claiming the narrator's life. Without this, every "I watched him tear it
# up" would be counted as holding the tearing-up.
_CLAIM_REPORT_RE = re.compile(
    r"\b(?:watch(?:ed|es|ing)?|saw|seen|see|hear(?:d|s|ing)?|listen(?:ed|s|ing)?|"
    r"notic(?:ed|es|ing)|observ(?:ed|es|ing)|stood by|witness(?:ed|es|ing)?|"
    r"know|knew|known|learn(?:ed|s)?|found out|realiz(?:ed|e|es|ing)|"
    r"understand|understood|believ(?:ed|e|es)|suspect(?:ed|s)?)\b", re.I)
_CLAIM_THIRD_RE = re.compile(r"\b(?:he|him|his|she|her|hers|they|them|their)\b", re.I)


def _claim_stem(word: str) -> str:
    """A word with its ending taken off, so "fired" and "fire" are one anchor.

    Crude on purpose: the tool has no dictionary and does not want one. "fired" ->
    "fir" and "fire" -> "fir" is the whole trick - the trailing e is dropped on both
    sides so a verb and its past tense land on the same string.
    """
    w = (word or "").lower()
    for suf in _CLAIM_SUFFIXES:
        if len(w) - len(suf) >= 4 and w.endswith(suf):
            w = w[:-len(suf)]
            break
    if len(w) >= 4 and w.endswith("e"):
        w = w[:-1]
    return w


def _claim_anchors(sentence: str) -> dict:
    """The facts a sentence carries: its figures, the names in it, its content stems."""
    body = sentence or ""
    nums = {n.replace(",", "").rstrip(".") for n in _CLAIM_NUM_RE.findall(body)}
    names: set = set()
    stems: set = set()
    for raw in _CLAIM_WORD_RE.findall(body):
        low = raw.lower().replace("\u2019", "'").strip("-'")
        # A contraction is its verb: "didn't" is "didn", which is a word that carries
        # nothing. Left whole it became a six-letter stem shared by every account.
        base = low.split("'")[0]
        if (not low or low in _CLAIM_STOP or base in _CLAIM_STOP
                or low in _CLAIM_SKIP_NAMES):
            continue
        if raw[:1].isupper():
            names.add(low)          # a person or a date, never also a content stem
            continue
        st = _claim_stem(low)
        st = _CLAIM_SYNONYMS.get(st, st)
        if len(st) >= 3:
            stems.add(st)
    return {"nums": nums, "names": names, "stems": stems}


def _claim_match(claim: dict, held: dict) -> dict:
    """The anchors `held` shares with `claim`, or {} when it is not the same fact.

    Three ways to be the same claim, each of them a thing a paraphrase preserves:
      * the FIGURES. Every figure of A's is in B, and there are two of them or B shares
        a content word. A figure on its own is not the claim: measured over the shipped
        families on 2026-10-30, a lone "$1,200" matched an account that only said "I
        didn't know he was owed $1,200" - a report of a fact, not a claim to it.
      * the NAMES. Half of A's names or more, half of A's content or more: the sentence
        is about the same people doing the same kind of thing.
      * the CONTENT. A sentence with no figure and no name is the same claim when most
        of its content words are in B's - "a paycheck" and "that month" are.
    """
    nums, names, stems = claim["nums"], claim["names"], claim["stems"]
    shared_nums = set(nums) & set(held["nums"])
    shared_names = set(names) & set(held["names"])
    shared_stems = set(stems) & set(held["stems"])
    if nums and set(nums) <= set(held["nums"]) and (len(nums) >= 2 or shared_stems):
        return {"numbers": sorted(shared_nums), "stems": sorted(shared_stems)}
    if (shared_names and len(shared_names) * 2 >= len(names) and shared_stems
            and len(shared_stems) * 2 >= len(stems)):
        return {"names": sorted(shared_names), "stems": sorted(shared_stems)}
    # Two short words in common is a turn of phrase, not a fact: measured over the 45
    # shipped families on 2026-10-30, "I didn't just walk away" matched on {walk, away}
    # and read as a theft. Two content words still make a claim when one of them is a
    # substantial one ("paycheck", "credit", "hallway"), and a synonym bucket counts as
    # substantial by definition - the two sentences chose different words for one fact.
    if (not nums and not names and len(shared_stems) >= 2
            and len(shared_stems) * 5 >= len(stems) * 3
            and (len(shared_stems) >= 3 or any(len(s) >= 6 for s in shared_stems)
                 or (shared_stems & _CLAIM_SYNONYM_BUCKETS))):
        return {"stems": sorted(shared_stems)}
    return {}


# ---------------------------------------------------------------------------
# zero words: the same loss, when not one content word is shared
# ---------------------------------------------------------------------------
# `_claim_match()` above needs a word to agree on. A rewrite can drop every one:
# "I didn't get a paycheck for that month" comes back as "The money never arrived".
# Nothing is copied and nothing is shared, so the count cannot see it.
#
# Catching that without a model means deciding WHICH LOSS a sentence is about, and
# that was measured before it was written (2026-10-31, 45 shipped families). Four
# designs were tried and every one was read by hand:
#
#   a stake word plus any loss word ..............  79 hits, ~0 the same fact
#   plus the kind of loss (gone/taken/removed) ...  40 hits, ~0 the same fact
#   a closed list of specific losses ............  14 hits, ~2 the same fact
#   the same, whole words only ..................  10 hits, ~1 the same fact
#
# This corpus is saturated with money, work and home, and "I didn't ..." starts most
# of its sentences, so a bag of loss words pairs up almost anything with anything.
# What DID hold up is narrower: when the two sentences keep the same figure or the
# same name, they are talking about one fact and the loss names it. That is the rule
# that counts. Same loss and no anchor at all is real too - one of the ten was - but
# it cannot be told from the other nine without reading, so it is REPORTED and never
# counted. A gate that refuses the wrong rewrite is worse than a gate that misses one.
_CLAIM_LOSSES = {
    # money that was due and did not come
    "wages_unpaid": (
        "money cash cheque check pay payment paid wage wages salary paycheck payroll"
        " earnings income funds balance dollar dollars cent cents bonus commission"
        " tip debt arrears dues invoice refund buck",
        "missing gone unpaid owed owing withheld docked short stopped halted delayed"
        " overdue pending bounced failed refused denied absent empty arrive arrived",
        True),
    # money held back up front
    "deposit_withheld": (
        "deposit bond security",
        "missing gone kept withheld owed owing unpaid short returned return arrive"
        " arrived refund lost lose took taken gone",
        True),
    # an idea taken as somebody else's
    "credit_taken": (
        "credit recognition authorship author idea design praise applause byline"
        " attribution patent trophy award promotion mention project",
        "took take taken stole steal stolen claimed kept grabbed pocketed seized"
        " confiscated appropriated swiped lifted hijacked",
        False),
    # out of the job
    "job_lost": (
        "job jobs work position role contract employment career post shift roster"
        " place",
        "fired dismissed sacked terminated removed expelled barred cut lost lose laid"
        " slip papers door gone",
        False),
    # out of the house
    "home_lost": (
        "home house flat apartment property room doorway door key keys lease"
        " tenancy eviction lodger deed",
        "evicted kicked locked barred taken took seized confiscated gone emptied"
        " removed lost lose",
        False),
    # hours that were worked and not counted
    "hours_denied": (
        "hour hours overtime weekend night shift roster clock",
        "denied refused unpaid cut cancelled canceled skipped withheld dropped short"
        " missing",
        True),
    # an animal given away
    "pet_taken": (
        "dog dogs cat cats puppy kitten pet bird parrot hamster animal",
        "took take taken kept stole steal stolen gave given rehomed surrendered gone"
        " removed",
        False),
}
# The synonym buckets of `_CLAIM_SYNONYMS` arrive as bucket names, not as words.
_CLAIM_LOSS_BUCKETS = {"wages": "wages_unpaid", "unpaid": "wages_unpaid",
                       "deposit": "deposit_withheld", "dismiss": "job_lost"}
# The verbs that would have HANDED the thing over. Only these turn a negation into a
# loss: "I didn't get a paycheck" is one, "I didn't think about who would have to pay"
# is not, and "I never took a cent" is the opposite of one.
_CLAIM_RECEIPT = frozenset("""
    get got receive received arrive arrived come came return returned land landed
    deliver delivered hand handed send sent see saw shown show appear appeared paid
""".split())
_CLAIM_NEG_RE = re.compile(r"\b(?:no|not|never|none|nothing|nobody|neither|nor)\b|"
                           r"n['\u2019]t\b", re.I)
# A month or a day is when, not what: it never decides which loss a sentence holds.
_CLAIM_WHEN = frozenset("""
    january february march april may june july august september october november
    december monday tuesday wednesday thursday friday saturday sunday month months
    week weeks year years day days today yesterday tomorrow morning evening night
""".split())


@lru_cache(maxsize=1)
def _claim_loss_table() -> dict:
    """`_CLAIM_LOSSES` with every form of every word it names, built once."""
    out: dict = {}
    for name, (objects, signals, by_negation) in _CLAIM_LOSSES.items():
        out[name] = {"object": frozenset(objects.split()),
                     "signal": frozenset(signals.split()),
                     "negation": bool(by_negation)}
    for bucket, loss in _CLAIM_LOSS_BUCKETS.items():
        if loss in out:
            out[loss]["object"] = out[loss]["object"] | {bucket}
    return out


def claim_loss(sentence: str) -> str:
    """The one loss a sentence is about, or "" when it could be about none or two.

    A loss needs the thing that was lost AND the way it was lost; the thing alone is
    the subject of the story, not a fact in it. When two losses both fit, the sentence
    accuses nobody: an ambiguous sentence is not evidence.
    """
    table = _claim_loss_table()
    toks = [t.lower().replace("\u2019", "'")
            for t in _CLAIM_WORD_RE.findall(sentence or "")]
    if not toks:
        return ""
    # a delivery verb with a negation in front of it: the thing never came
    never_came = False
    for i, t in enumerate(toks):
        if t in _CLAIM_RECEIPT and any(
                _CLAIM_NEG_RE.search(w) for w in toks[max(0, i - 4):i]):
            never_came = True
            break
    # a stem is looked up through the synonym table as well: "fired" is the `dismiss`
    # bucket, and that is the word `job_lost` names
    stems = [_CLAIM_SYNONYMS.get(_claim_stem(t), _claim_stem(t)) for t in toks]
    fired: list = []
    for name, loss in table.items():
        obj_at = [i for i, t in enumerate(toks)
                  if t in loss["object"] or stems[i] in loss["object"]]
        if not obj_at:
            continue
        signalled = any(t in loss["signal"] or s in loss["signal"]
                        for t, s in zip(toks, stems))
        if signalled or (loss["negation"] and never_came):
            fired.append((obj_at[0], name))
    if not fired:
        return ""
    fired.sort()
    if len(fired) > 1 and fired[0][0] == fired[1][0]:
        return ""                 # both start at the same word: no way to choose
    return fired[0][1]


def _claim_zero_words(claim: dict, held: dict, loss_a: str,
                      loss_b: str, sent_a: str = "", sent_b: str = "") -> dict:
    """The anchor two sentences of one loss still share, or {} when nothing is shown.

    Called only after `_claim_match()` has failed, so the two sentences have no content
    word in common. What is left to prove they are one fact is the figure or the name:
    "I never got my $1,200" and "the money never arrived, $1,200" are the same loss
    about the same amount, and the amount is the fact. Without an anchor the loss alone
    cannot carry it - measured above, nine of ten such pairs are strangers.
    """
    if not loss_a or loss_a != loss_b:
        return {}
    if claim["stems"] & held["stems"]:
        return {}                 # they do share a word: `_claim_match()` decided
    # A clock is when, not how much. "12:05" splits into 12 and 05, and two accounts
    # that happen to mention the same time are not asserting the same loss: on
    # 2026-10-31 that paired "I swiped in at 12:05 pm" with "I noticed the badge IDs
    # flashing on the monitor".
    clock = _claim_clock_figures(sent_a) | _claim_clock_figures(sent_b)
    nums = sorted((set(claim["nums"]) & set(held["nums"])) - clock)
    names = sorted(set(claim["names"]) & set(held["names"]))
    if not nums and not names:
        return {}
    # `zero_words` is what makes the report honest: the same figure with a shared word
    # is an ordinary claim, and printing it as "not one word in common" would be a lie.
    out = {"loss": loss_a, "zero_words": True}
    if nums:
        out["numbers"] = nums
    if names:
        out["names"] = names
    return out


def _claim_clock_figures(sentence: str) -> set:
    """The digits of a clock time: `hm` in "12:05", not a figure the claim is about."""
    body = sentence or ""
    out: set = set()
    for h, m in re.findall(r"\b(\d{1,2}):(\d{2})\b", body):
        out.add(h)
        out.add(m)
        out.add(m.lstrip("0") or m)
        out.add("0" + m.lstrip("0") if m.lstrip("0") else m)
    return out


def _claim_zero_word_candidates(claim: dict, held: dict, loss_a: str,
                                loss_b: str) -> dict:
    """A same-loss pair with no shared word AND no shared figure: reported, not counted."""
    if not loss_a or loss_a != loss_b:
        return {}
    if claim["stems"] & held["stems"]:
        return {}
    if (claim["nums"] & held["nums"]) or (claim["names"] & held["names"]):
        return {}
    return {"loss": loss_a}


def _claim_witnessed(sentence: str) -> bool:
    """True when a sentence reports what its speaker saw of somebody else."""
    body = sentence or ""
    return bool(_CLAIM_REPORT_RE.search(body) and _CLAIM_THIRD_RE.search(body))


def _claim_quoted(sentence: str) -> bool:
    """True when a sentence quotes somebody's words instead of stating a fact."""
    return bool(_CLAIM_QUOTE_RE.search(sentence or ""))


def continuity_claims(texts: dict, canon: str = "origin",
                      min_words: int = CONTINUITY_CLAIM_MIN_WORDS) -> dict:
    """How many of the narrator's facts each account still asserts, in any words.

    Returns `{ok, total, distinct, narrator_claims, accounts, exempt, witnessed,
    shared_closer, skipped}`, where each account lists the narrator sentence it still
    claims and the line that claims it. `ok` is `total == 0`, and the same accounts
    always give the same number: this is a fact about the text, not a sample.

    A claim is only a claim when the account states it AS ITS OWN - the sentence has to
    speak in the first person - and only when it does not merely report what the
    narrator did (the witness allowance above). A word-for-word copy is left to
    `continuity_ownership()`: it is one theft, and counting it twice would make a repair
    that gives a copied sentence back look like it gave two back.

    The family's shared closing question is passed over like everywhere else, and the
    number passed over is reported as `exempt`.
    """
    body = (texts.get(canon) or "").strip()
    siblings = [a for a in ("villain_pov", "bystander_pov")
                if a != canon and (texts.get(a) or "").strip()]
    closer = continuity_shared_closer(texts, canon)
    closer_key = _ownership_norm(closer)
    out: dict = {"ok": True, "total": 0, "distinct": 0, "canon": canon,
                 "min_words": int(min_words), "narrator_claims": 0,
                 "accounts": {}, "skipped": "", "exempt": 0, "witnessed": 0,
                 "quoted": 0, "shared_closer": closer, "possible": []}
    if not body or not siblings:
        out["skipped"] = "needs the narrator's account and one follow-up"
        return out
    claims: list = []
    for sent in continuity_narrator_sentences(body, min_words):
        key = _ownership_norm(sent)
        if closer_key and key == closer_key:
            out["exempt"] += 1          # the family's own question, shared by rule
            continue
        anchors = _claim_anchors(sent)
        # Nothing specific to hold: no figure, no name, and not even two content words
        # to agree on. "I was there." is not a claim anybody can be caught keeping.
        if not anchors["nums"] and not anchors["names"] and len(anchors["stems"]) < 2:
            continue
        claims.append((key, sent, anchors, claim_loss(sent)))
    out["narrator_claims"] = len(claims)
    taken: set = set()
    possible_seen: set = set()
    for acct in siblings:
        hits: list = []
        seen: set = set()
        for held in split_sentences(texts.get(acct) or ""):
            line = held.strip()
            if not line or not _OWN_PERSON_RE.search(line):
                continue                # B is not claiming it as B's own life
            held_key = _ownership_norm(line)
            if closer_key and held_key == closer_key:
                continue
            if _claim_witnessed(line):
                out["witnessed"] += 1
                continue
            anchors = _claim_anchors(line)
            held_loss = claim_loss(line)
            for key, sent, claim, sent_loss in claims:
                if key in seen:
                    continue
                if key and key in held_key:
                    continue            # word for word: ownership's theft, not a claim
                shared = _claim_match(claim, anchors)
                if not shared:
                    # Not one content word in common, so the words decided nothing.
                    # The loss and a kept figure or name still can.
                    shared = _claim_zero_words(claim, anchors, sent_loss, held_loss,
                                               sent, line)
                if not shared:
                    candidate = _claim_zero_word_candidates(claim, anchors, sent_loss,
                                                            held_loss)
                    if candidate and (key, held_key) not in possible_seen:
                        possible_seen.add((key, held_key))
                        out["possible"].append(dict(candidate, account=acct,
                                                    quote=sent, held=line))
                    continue
                if _claim_quoted(sent) and _claim_quoted(line):
                    out["quoted"] += 1   # the same quoted line, in both voices
                    continue
                hits.append({"quote": sent, "held": line, "shared": shared})
                seen.add(key)
                taken.add(key)
                break
        out["accounts"][acct] = {"count": len(hits), "claims": hits}
        out["total"] += len(hits)
    out["distinct"] = len(taken)
    out["ok"] = out["total"] == 0
    out["possible"].sort(key=lambda p: (p.get("account") or "", p.get("loss") or ""))
    return out


def claims_brief(cla: dict, limit: int = 4) -> list:
    """The claim count as lines a run report can print."""
    lines: list = []
    for acct, v in (cla.get("accounts") or {}).items():
        for hit in (v.get("claims") or [])[:limit]:
            got = hit.get("shared") or {}
            shared = []
            for k in ("numbers", "names", "stems"):
                shared.extend(got.get(k) or [])
            if got.get("zero_words"):
                lines.append("%s: \"%s\" - the same loss as \"%s\" with not one content "
                             "word in common, only the %s"
                             % (acct, (hit.get("quote") or "")[:80],
                                (hit.get("held") or "")[:80],
                                ", ".join(shared[:4])))
                continue
            lines.append("%s: \"%s\" - the same claim, in other words (%s)"
                         % (acct, (hit.get("quote") or "")[:80], ", ".join(shared[:4])))
        if v.get("count", 0) > limit:
            lines.append("%s: ... and %d more narrator claim(s) not printed"
                         % (acct, v["count"] - limit))
    # Same loss, no shared word, no shared figure: real or coincidence, and the tool
    # cannot tell. Printed so a reader sees it, never added to the count.
    for p in (cla.get("possible") or [])[:limit]:
        lines.append("%s: POSSIBLE (not counted) \"%s\" and \"%s\" are one %s and share "
                     "no word - read them"
                     % (p.get("account"), (p.get("quote") or "")[:70],
                        (p.get("held") or "")[:70], p.get("loss")))
    if len(cla.get("possible") or []) > limit:
        lines.append("... and %d more possible pair(s) not printed"
                     % (len(cla["possible"]) - limit))
    return lines


# "Ms." is a title, not a name. On 2026-10-29 a nursing-home family whose offender
# the bible calls "Ms. Santos" was handed the identity note "ACCOUNT B's I is Ms.
# Santos. 'Ms.' is B", so the model could not match the "Ms. Santos" in the narrator's
# account to B at all - and flagged B for its own three acts ("I posted the reprimand",
# "I called payroll"), every one of them with the owner named as "Ms. Santos".
_NAME_HONORIFICS = {"mr", "mrs", "ms", "miss", "dr", "prof", "sir", "madam", "mx",
                    "lady", "father", "sister", "brother", "officer", "coach"}


def _person_tokens(name: str) -> list:
    """A name with its honorific dropped, so "Ms. Santos" yields ["Santos"]."""
    toks = [t for t in re.split(r"\s+", (name or "").strip()) if t]
    while len(toks) > 1 and toks[0].rstrip(".").lower() in _NAME_HONORIFICS:
        toks = toks[1:]
    return toks


def continuity_name_forms(bible: dict | None, canon_text: str = "") -> dict:
    """The narrator's first name, B's full name, and every form of B's name A uses.

    A calls him "Uncle Marco", the bible calls him "Marco Alvarez", and a model will
    not join those up on its own. The forms are found in A's text rather than guessed,
    so a name A never uses is never offered. An honorific is not a name: the first
    name B goes by is the first token after it, and the bible's whole string ("Ms.
    Santos") is offered too, because that is how the narrator writes her.
    """
    if not isinstance(bible, dict):
        return {}
    v = ((bible.get("villain") or {}).get("name") or "").strip()
    n = ((bible.get("narrator") or {}).get("name") or "").strip()
    toks = _person_tokens(v)
    if not toks:
        return {}
    first_v = toks[0]
    low = (canon_text or "").lower()
    forms = []
    for cand in ("Uncle " + first_v, "Aunt " + first_v, first_v, v):
        if cand.lower() in low and cand not in forms:
            forms.append(cand)
    return {"villain": v, "first_villain": first_v,
            "first_narrator": n.split()[0] if n else "the narrator", "forms": forms}


def continuity_owned_facts(canon_text: str, bible: dict | None, acct: str,
                           limit: int = 6) -> list:
    """Sentences of A that name B - the only material a replacement may draw on.

    The repair brief asked for "something B's own account can support" and left the
    model to hunt for it, so it filled the gap by restating the borrowed event in its
    own words. This hands over what is already B's, taken from A's text rather than
    invented, which is the difference between giving a fact back and inventing one.
    """
    f = continuity_name_forms(bible, canon_text)
    if not f or acct != "villain_pov" or not f["forms"]:
        return []
    out: list = []
    for sent in split_sentences(canon_text or ""):
        body = sent.strip()
        if not body:
            continue
        if any(re.search(r"\b" + re.escape(form) + r"\b", body, re.I)
               for form in f["forms"]):
            out.append(body)
        if len(out) >= limit:
            break
    return out


def continuity_identity(bible: dict | None, acct: str, canon_text: str = "") -> str:
    """Who is speaking in B, and every name A uses for them.

    The first live run of this check (2026-10-23) read B's "I" as the narrator and
    flagged B for owning its own signature, then for owning its own laugh. A name in
    the brief is not enough: A calls the offender "Uncle Marco", the bible calls him
    "Marco Alvarez", and the model will not join those up on its own. So this states
    the narrator's name and every surface form of B's name that A actually uses - the
    forms are found in A's text, not guessed.
    """
    if not isinstance(bible, dict) or acct != "villain_pov":
        return ""
    f = continuity_name_forms(bible, canon_text)
    if not f:
        return ""
    v, first_v, first_n, forms = f["villain"], f["first_villain"], f["first_narrator"], f["forms"]
    named = ""
    if forms:
        named = " ACCOUNT A refers to B as %s." % ", ".join("'%s'" % f for f in forms)
    return ("WHO IS SPEAKING. ACCOUNT A's \"I\" is %s, its narrator. ACCOUNT B's "
            "\"I\" is %s.%s %s is B, so anything ACCOUNT A says %s did - laughed, "
            "signed, lost, was blamed for - is B's own life and B may state it. Do NOT "
            "report a sentence of B for owning an act or a loss that A attributes to "
            "%s."
            % (first_n, v, named, first_v, first_v, first_v))


def continuity_witness_brief(acct: str) -> str:
    """What an onlooker's account is FOR - the permission the audit used to withhold.

    The brief said where the fault was ("an event A gives to its own I, given to B's
    I") and a model reading it still flagged B for WATCHING. The live run of
    2026-10-29 on the nursing-home family returned 12 contradictions, and the four it
    printed were "I clocked in at 8 AM and stayed until 5 PM" - the shift the place
    ran on, which everyone who worked it shared - and "I never read his email", a
    denial rather than a claim. Asking the repair to give those back is what made a
    411-word onlooker account invent five new sentences to stay level, and the rewrite
    was then refused for the sentences it invented.

    So the onlooker is told what it may state - the act it saw, the room it stood in -
    and what is still a theft: the act as its own, the loss as its own, and a fact
    personal to A. The offender's account never gets this note: it does not exist to
    report A, it exists to answer for something.
    """
    if acct != "bystander_pov":
        return ""
    return ("WHAT B'S ACCOUNT IS FOR. ACCOUNT B is an onlooker who was standing in the "
            "same room while ACCOUNT A's narrator did the thing this family is about. "
            "Retelling what A did - \"I watched him tear it up\", \"I heard him say "
            "it to her\", \"he walked past me\" - is what this account is for, so "
            "watching is not owning and it is NOT reported. B was in that room: the "
            "hours the place ran on, the rule everybody working there worked under, "
            "the row the whole room heard and the sight of A's act are things B may "
            "state. Report a sentence only where B takes something only ONE person "
            "can have: the act itself (\"I was the one who fired her\"), the loss "
            "itself (\"I lost that month's pay for it\"), or a fact personal to A - "
            "a letter addressed to A, A's testimony, A's private conversation, A's "
            "name on the line. Say what B watched in B's own words, never in A's.")


def continuity_self_claim(item: dict, acct: str, bible: dict | None,
                          canon_text: str) -> bool:
    """True when the audit's own reason says A gave the quote to B itself.

    The victim of this fault is the offender's account, which exists to state what it
    did: "I posted the reprimand", "I called payroll". The brief has always said so -
    `continuity_identity()` states that whatever A says B did is B's own life - but on
    2026-10-29 the model flagged seven of those sentences anyway and named the owner in
    the `why` field as "Ms. Santos", which is B. A list that refutes itself on its own
    row is not an opinion to weigh; it is a reply to discard, the same way a quote that
    is not in the account is discarded.

    Narrow on purpose: only the account whose acts A names, only when the reason names
    one of B's own names found in A's text, and never when the narrator's name is in
    the reason too - a sentence that names both people is a third person's business and
    stays a contradiction until the audit says otherwise.
    """
    if acct != "villain_pov":
        return False
    why = (item.get("why") or "").lower()
    f = continuity_name_forms(bible, canon_text)
    if not why or not f or not f.get("forms"):
        return False
    named_b = [x for x in f["forms"] if x.lower() in why]
    if not named_b:
        return False
    narrator = (f.get("first_narrator") or "").lower()
    return not (narrator and narrator in why
                and narrator not in [x.lower() for x in named_b])


def _continuity_scan(gen, texts: dict, verbose: bool = True,
                     canon: str = "origin", bible: dict | None = None) -> dict:
    """One pass over the accounts: does each agree with the narrator's facts?

    A quote the model returns is only counted when it is really in the account, so an
    invention cannot block a family. A call that fails records itself as unavailable
    and does not block either: an audit that did not run is not a verdict.

    One pass is a sample. `continuity_audit()` is the verdict, and it confirms a clean
    reading with a second pass; this is the pass it confirms.
    """
    out: dict = {"accounts": {}, "ok": True, "missed": [], "calls": 0,
                 "limit": CONTINUITY_MAX, "self_dropped": 0}
    body = (texts.get(canon) or "").strip()
    siblings = [a for a in ("villain_pov", "bystander_pov")
                if a != canon and (texts.get(a) or "").strip()]
    if not body or not siblings:
        out["skipped"] = "needs the narrator's account and one follow-up"
        return out
    norm = lambda t: " ".join((t or "").split())
    canon_norm = norm(body)
    # The half of the verdict no model can vary: narrator-only sentences still sitting
    # in this account word for word. It is computed before the calls, survives a call
    # that fails, and is appended to the contradictions below so the repair is asked
    # to give those sentences back like any other.
    own = continuity_ownership(texts, canon=canon)
    out["ownership"] = own
    # The other half of the same discipline: a fact of A's still asserted in B's own
    # words. Also counted from the text before any call, so it survives an outage and
    # cannot be sampled away - it is what a paraphrase is judged by.
    cla = continuity_claims(texts, canon=canon)
    out["claims"] = cla
    # The family's one closing question, which both accounts are REQUIRED to share.
    # A model that names it has named the family's own line, not a theft, and asking
    # the repair to give it back fights the brief's "keep the ending" - the live
    # refusal of 2026-10-28 was exactly that argument with itself.
    closer_key = _ownership_norm(continuity_shared_closer(texts, canon))
    out["shared_closer"] = (own.get("shared_closer") or "")
    out["shared_dropped"] = 0
    for acct in siblings:
        acct_body = (texts.get(acct) or "").strip()
        system, user = continuity_prompts(body, canon, acct, acct_body)
        # Who is speaking, and what B's account is FOR. The offender's note names him;
        # the onlooker's says the thing no name can: this account exists to retell what
        # A did, so watching is not owning.
        _notes = [n for n in (continuity_identity(bible, acct, body),
                              continuity_witness_brief(acct)) if n]
        if _notes:
            user = "\n\n".join(_notes) + "\n\n" + user
        try:
            # An exhaustive list costs more to produce, and the live run of 2026-10-24
            # showed 2400 was still too small for this model: the first call came back
            # with no JSON at all ("reasoning ate the budget") and only the escalated
            # 3600-token retry answered, so every audit paid twice for an answer it
            # could have had once. The budget is now the one that actually replies.
            data = gen.chat_json(system, user, max_tokens=3600,
                                 tag="%s:continuity" % acct)
        except Exception as exc:                       # network, 429, unparseable
            out["accounts"][acct] = {"ok": True, "contradictions": [],
                                     "unverified": [], "error": "%s: %s"
                                     % (type(exc).__name__, str(exc)[:160])}
            continue
        out["calls"] += 1
        found: list = []
        dropped: list = []
        for item in (data.get("contradictions") or [])[:12]:
            if not isinstance(item, dict):
                continue
            quote = (item.get("quote") or "").strip()
            if not quote:
                continue
            q = norm(quote)
            if closer_key and _ownership_norm(quote) == closer_key:
                out["shared_dropped"] += 1      # the family's question, shared by rule
                continue
            # The audit's own reason naming B makes it B's own act, not a theft.
            if continuity_self_claim(item, acct, bible, body):
                out["self_dropped"] += 1
                continue
            # A quote already in A is A's own line being reported as B's, which is a
            # different fault (borrowed wording) and rule 4.5.7 catches it.
            if q in norm(acct_body) and q not in canon_norm:
                found.append({"quote": quote, "why": (item.get("why") or "")[:300]})
            else:
                dropped.append(quote[:140])
        # The copied sentences, counted from the text. A sample of the audit can miss
        # one and can name a different one next time; this cannot, which is what makes
        # "zero" something a repair can actually reach.
        _seen = [norm(c["quote"]) for c in found]
        for hit in ((own["accounts"].get(acct) or {}).get("sentences") or []):
            q = norm(hit["quote"])
            if not q or any(q in s or s in q for s in _seen):
                continue                  # the model already named this sentence
            found.append({"quote": hit["quote"],
                          "why": "a narrator-only sentence of ACCOUNT A, held word "
                                 "for word",
                          "deterministic": True})
            _seen.append(q)
        ok = len(found) <= CONTINUITY_MAX
        out["accounts"][acct] = {"ok": ok, "contradictions": found,
                                 "unverified": dropped}
        if not ok:
            out["missed"].append(acct)
    out["ok"] = not out["missed"]
    if verbose:
        for a, v in out["accounts"].items():
            if v.get("error"):
                print("      \u26a0\ufe0f  continuity: %s not checked (%s)"
                      % (a, v["error"]))
            elif v["ok"]:
                print("      \u2705 continuity: %s agrees with the narrator "
                      "(%d quote(s) dropped as not in the text)"
                      % (a, len(v["unverified"])))
        if own.get("total"):
            print("      \U0001f4cf continuity: %d narrator-only sentence(s) held word "
                  "for word, counted from the text (%s)"
                  % (own["total"], ", ".join("%s %d" % (a, v["count"])
                                             for a, v in own["accounts"].items()
                                             if v["count"])))
        if own.get("exempt"):
            print("      \U0001f4cf continuity: %d shared closing question(s) not "
                  "counted (\"%s\" is the family's own line)"
                  % (own["exempt"], (own.get("shared_closer") or "")[:70]))
        if cla.get("total"):
            print("      \U0001f4d0 continuity: %d narrator claim(s) still asserted "
                  "in another account's own words, counted from the text (%s)"
                  % (cla["total"], ", ".join("%s %d" % (a, v["count"])
                                             for a, v in cla["accounts"].items()
                                             if v["count"])))
            for line in claims_brief(cla, limit=2):
                print("      \U0001f4d0 continuity: " + line)
        if cla.get("witnessed"):
            print("      \U0001f4d0 continuity: %d sentence(s) that report what the "
                  "speaker watched are not counted as claims" % cla["witnessed"])
        if out.get("self_dropped"):
            print("      \U0001f4cf continuity: %d audit quote(s) were B's own acts - "
                  "the reason names B - and were dropped" % out["self_dropped"])
        if out.get("shared_dropped"):
            print("      \U0001f4cf continuity: %d audit quote(s) were the family's "
                  "closing question and were dropped" % out["shared_dropped"])
        for line in continuity_brief(out):
            print("      \U0001f6a9 continuity: " + line)
    return out


def continuity_audit(gen, texts: dict, verbose: bool = True,
                     canon: str = "origin", bible: dict | None = None,
                     confirm: int = CONTINUITY_CONFIRM) -> dict:
    """The family's verdict, with "clean" spending a second call to be sure.

    A dirty reading is returned as it is: one contradiction is a thing to act on, and
    a second opinion cannot turn it into a clean family. A clean reading is confirmed
    by auditing the same text again, because that is the reading a single sample can
    get wrong - the untouched draft of 2026-10-24 came back 5, then 3, then 7.

    If the confirming audit disagrees, ITS contradictions are the verdict and
    `disagreed` is set: reporting the luckier of two samples as a clean family is the
    fault this exists to stop. A rewrite that clears the audit is confirmed by the
    same rule, since `continuity_pass()` reads `ok` from here.

    Cost: a dirty family still costs one call per account; a clean one costs two. An
    account whose call failed cannot confirm anything, so an outage is not paid for
    twice - it stays "unchecked" exactly as before.
    """
    out = _continuity_scan(gen, texts, verbose=verbose, canon=canon, bible=bible)
    out["passes"] = 1
    out["disagreed"] = False
    if out.get("skipped") or not out.get("ok"):
        return out
    if any(v.get("error") for v in (out.get("accounts") or {}).values()):
        return out
    want = max(2, int(confirm or 2))
    while out["passes"] < want:
        again = _continuity_scan(gen, texts, verbose=False, canon=canon,
                                 bible=bible)
        out["passes"] += 1
        out["calls"] = int(out.get("calls") or 0) + int(again.get("calls") or 0)
        if again.get("ok"):
            continue
        left = sum(len(v.get("contradictions") or [])
                   for v in (again.get("accounts") or {}).values())
        out["ok"] = False
        out["accounts"] = dict(again.get("accounts") or {})
        out["missed"] = list(again.get("missed") or [])
        out["disagreed"] = True
        # The copied sentences are the same on both passes by construction, so the
        # deterministic count is never the thing that disagreed - but it is carried
        # from the pass whose accounts are now the verdict.
        out["ownership"] = again.get("ownership") or out.get("ownership") or {}
        out["claims"] = again.get("claims") or out.get("claims") or {}
        if verbose:
            print("      \u26a0\ufe0f  continuity: two audits of the same text disagree "
                  "- the second found %d contradiction(s), so this is not a clean "
                  "family" % left)
            for line in continuity_brief(out):
                print("      \U0001f6a9 continuity: " + line)
        return out
    if verbose:
        print("      \u2705 continuity: %d audits agree the accounts match the narrator"
              % out["passes"])
    return out


def continuity_moved(still: list, draft: str) -> list:
    """Quotes against the rewrite that the draft never contained - the theft, moved.

    A rewrite may only touch the flagged sentences, so a contradiction found in the
    rewrite that is not in the draft was WRITTEN BY the rewrite. That is the theft
    changing hands rather than being given back: on 2026-10-23 a family went 4 -> 1 ->
    3, each step handing the borrowed event to a different sentence. Fewer is not
    fixed, and a moved sentence is not a repair.

    Since 2026-10-30 this is a COMPARISON, not a veto. A repair replaces the flagged
    sentences, so its replacements are always sentences the draft never had, and an
    audit will sometimes read one of them as the theft in new words. While a number can
    still fall - the counted copies, or a narrator claim - that is what decides; the
    onlooker of the repaired family was held up for three live attempts on 2026-10-29,
    each "fixed 4, moved 1", because no number could fall with the copies at zero.

    `continuity_pass()` therefore refuses a move only when the rewrite gave back NOTHING
    that can be counted - no copy and no claim - and the account reads no better. The
    4 -> 1 -> 3 churn of 2026-10-23 is still refused outright: a move into a text that
    reads WORSE is not progress however many sentences it replaced.
    """
    body = " ".join((draft or "").split())
    out: list = []
    for q in (still or []):
        qn = " ".join((q or "").split())
        if qn and qn not in body:
            out.append(q)
    return out


def continuity_in_place(candidate: str, draft: str) -> dict:
    """What the rewrite added that the draft never had, and what it took out.

    A repair may only SUBSTITUTE: give a flagged sentence back and put one sentence
    where it stood. What it may not do is write narration the draft never had - and
    that is exactly how the live run of 2026-10-25 lost: it gave back all four counted
    copies, added three sentences that were nowhere in the draft, the confirming audit
    read those three as the borrowed facts in new words, `continuity_moved()` refused
    the whole rewrite, and the count that was supposed to fall stayed at 4.

    `added` are the candidate's sentences the draft did not have, `dropped` the draft's
    the candidate no longer has, both counted once per distinct sentence. `ok` is
    `len(added) <= len(dropped)`: every new sentence stands where one was taken out, so
    the account comes back no longer than it went out. Merging two into one passes
    (1 <= 2) because no sentence was invented; splitting one into two does not (2 > 1),
    because the second half is a sentence the draft never had.
    """
    def one_pass(src: str) -> list:
        out: list = []
        seen: set = set()
        for s in split_sentences(src or ""):
            body = s.strip()
            key = _ownership_norm(body)
            if not body or not key or key in seen:
                continue
            seen.add(key)
            out.append(body)
        return out

    draft_sents = one_pass(draft)
    cand_sents = one_pass(candidate)
    have = {_ownership_norm(s) for s in draft_sents}
    now = {_ownership_norm(s) for s in cand_sents}
    added = [s for s in cand_sents if _ownership_norm(s) not in have]
    dropped = [s for s in draft_sents if _ownership_norm(s) not in now]
    return {"ok": len(added) <= len(dropped), "added": added, "dropped": dropped,
            "count_added": len(added), "count_dropped": len(dropped),
            "count_draft": len(draft_sents), "count_sentences": len(cand_sents),
            "over": max(0, len(added) - len(dropped))}


def continuity_fixed_most(found: int, kept: int) -> bool:
    """Did the rewrite replace most of the sentences it was shown?

    All-or-nothing threw away the only live rewrite that got anywhere: on 2026-10-24
    the model gave back six of seven thefts and left one, so the whole answer was
    refused and the family never moved at all. A rewrite that replaces more than half
    is worth the second audit - and the audit, not this count, is what decides.

    It is deliberately NOT "at least one": with one theft left, replacing none leaves
    `0 > 1` false, so the last sentence has to be really given back rather than
    audited around. That is the difference between chipping a family down round by
    round and calling a rewrite that changed nothing progress.
    """
    found, kept = max(0, int(found)), max(0, int(kept))
    return found - kept > kept


CONTINUITY_REPAIR_MIN_RATIO = 0.85     # a rewrite this much shorter cut a beat
CONTINUITY_REPAIR_MAX_RATIO = 1.20     # a rewrite this much longer padded it


def continuity_length_window(acct: str, draft: str) -> dict:
    """The word window a REPAIR is held to: the band, OR the draft's own length.

    The band is the contract an account is FORGED under, and it is the right measure
    for a draft that already meets it. It is the wrong measure for a draft that never
    did. Measured across the 41 shipped families on disk on 2026-10-25: `villain_pov`
    lands inside 690-753 in 16 of them and `bystander_pov` in 1, with a median of 489
    words - so the account that holds the copy is under the floor of its own band in
    40 of 41 families.

    Holding such a draft to the band cannot be satisfied by the repair it is asked
    for. `continuity_in_place()` forbids the rewrite from adding a sentence, so the
    only way from a 396-word draft into 690 is to invent narration - and the two live
    runs of 2026-10-25 were refused three times each at this gate before the copy was
    ever counted, on accounts of 396 and 489 words. A perfect in-place repair was
    built by hand and refused for being the length the draft already was.

    So there are two limbs, and a rewrite has to satisfy one of them:
      * the band, unchanged, for every account that meets it - which is what keeps the
        compression guard (a 743-word draft answered at 558 words is still refused),
      * level with the draft: 85% to 120% of the words it went out with, which is
        the one limb an account forged short can actually meet, and which still
        refuses a rewrite that cuts a beat or pads one.
    """
    lo, hi = word_band(acct)
    words = len((draft or "").split())
    return {"band": [lo, hi], "draft": words, "in_band": lo <= words <= hi,
            "own": [int(round(words * CONTINUITY_REPAIR_MIN_RATIO)),
                    int(round(words * CONTINUITY_REPAIR_MAX_RATIO))]}


def continuity_length_ok(window: dict, words: int) -> bool:
    """Is a rewrite of `words` words inside the window `continuity_length_window()` set?"""
    lo, hi = window.get("band") or (0, 0)
    if lo <= words <= hi:
        return True
    own_lo, own_hi = window.get("own") or (0, 0)
    # A draft of no words has no length to be level with, so the second limb cannot
    # answer for it - an empty draft is refused on the band alone.
    return bool(own_hi) and own_lo <= words <= own_hi


def continuity_repair_prompts(canon_text: str, canon: str, acct: str,
                              acct_text: str, contradictions: list,
                              bible: dict | None = None,
                              note: str = "") -> tuple:
    """Rewrite the sentences B took from somebody else - and nothing else."""
    window = continuity_length_window(acct, acct_text)
    lo, hi = window["band"]
    # What the rewrite is TOLD to aim at. For an account that meets its band this is
    # the band, exactly as before. For one forged short it is the draft's OWN length:
    # naming 690-753 to a 396-word account asks for 74% more words in the same breath
    # as forbidding a new sentence, and the live runs of 2026-10-25 answered 396, 463
    # and 78 words against a floor no in-place rewrite could reach.
    keep_lo, keep_hi = (lo, hi) if window["in_band"] else tuple(window["own"])
    length_rule = (
        "- Keep the account between %d and %d words, and keep the same number of "
        "paragraphs.\n" % (keep_lo, keep_hi)
        if window["in_band"] else
        "- This account is %d words, outside the %d-%d contract it was forged under. "
        "Do NOT pad it up to that band and do not cut it down to it: keep it between "
        "%d and %d words - level with the length it has now - and keep the same "
        "number of paragraphs.\n"
        % (window["draft"], lo, hi, keep_lo, keep_hi))
    listed = "\n".join('- "%s"\n  why it is not B\'s: %s'
                       % (c.get("quote", ""), (c.get("why") or "")[:180])
                       for c in (contradictions or [])[:8])
    system = (
        "You are the continuity editor on a family of first-person spoken accounts. "
        "Each account is its own video, told by a DIFFERENT person at the same events. "
        "ACCOUNT B has taken sentences that belong to somebody else, and your job is "
        "to give them back.\n\n"
        "The rule: a person may only claim their own life. An event that ACCOUNT A "
        "gives to its narrator, or to another named person, cannot also happen to B.\n\n"
        "- Rewrite ONLY the flagged sentences. Every other sentence stays word for "
        "word, in the same order.\n"
        "- Rewrite IN PLACE. ACCOUNT B has to come back with the SAME number of "
        "sentences it went out with: one sentence in, one sentence out. Replace each "
        "flagged sentence with exactly one sentence - do not split one into two, do "
        "not merge two into one, and do not add a sentence for rhythm, scenery or "
        "explanation. A rewrite that comes back with a sentence the draft never had "
        "is refused before it is read, because a new sentence is where a borrowed "
        "life goes to hide.\n"
        "- Give the borrowed event back by replacing it with something B's own account "
        "can support: what B did, said, was told, paid or lost.\n"
        "- A replacement may REPORT what ACCOUNT A's narrator did, seen from where B "
        "stood (\"I watched him sign it\", \"I heard the manager say it to him\"): "
        "that is B's own account and the audit no longer counts it as a theft. Say it "
        "in B's own words - a run copied out of A's account is still a copy.\n"
        "- The replacement has to CARRY A FACT: a number, a named person, a quoted "
        "line, or a thing B physically did. Never another sentence about what B "
        "thought or felt - that is how this account got padded the first time.\n"
        "- A rewrite is measured before it is kept. It is refused for the padding it "
        "ADDS - one new opinion sentence or one new sentence of scenery is enough - "
        "and is not charged for padding the draft already had.\n"
        "- If the account is over the %.1f%% opinion ceiling you may also turn its "
        "EXISTING opinion sentences into facts, but change no fact doing it.\n"
        "- Do NOT trade the theft for a paraphrase of it. \"Catherine told me the "
        "letter was mine to sign\" is the same theft as \"Catherine handed me the "
        "letter\": if the event is not B's, B cannot keep its content in other words.\n"
        "- Do NOT invent a new person, a new amount, or a new event to fill the space.\n"
        "- Keep the facts, the voice, the ending and the tense.\n"
        "- Return the full account only: no preamble, no notes, no headings.\n"
        % (COMMENTARY_MAX_PCT,) + length_rule + "\n" + SENTENCE_LAW)
    # The draft's own length is stated as well as the band. Measured live on
    # 2026-10-24: told only "690-753 words", the model came back at 558 words, because
    # a rewrite with no baseline to stay level with is a rewrite it can compress.
    # "You are 743 words now" gives it something to not fall below.
    # The sentence count is stated as well as the word count, and stated first: the
    # live run of 2026-10-25 was refused for coming back three sentences longer than
    # the draft, and "keep the same number of sentences" as a rule is not a number a
    # model can hold. "It is 46 sentences now and has to come back with 46" is.
    _sents = len(split_sentences(acct_text or ""))
    user = ("These sentences of ACCOUNT B claim what ACCOUNT A gives to someone else:"
            "\n\n%s\n\n"
            "ACCOUNT A (the account that owns those facts):\n\n%s\n\n"
            "ACCOUNT B, to repair (%d sentences and %d words now; it has to come back "
            "with exactly %d sentences, between %d and %d words):\n\n%s\n\n"
            "Return ACCOUNT B with only those sentences replaced: one replacement "
            "for each of the %d flagged sentence(s), so the account keeps its %d "
            "sentences, and still between %d and %d words."
            % (listed, canon_text, _sents, len((acct_text or "").split()), _sents,
               keep_lo, keep_hi, acct_text, len((contradictions or [])[:8]), _sents,
               keep_lo, keep_hi))
    _owned = continuity_owned_facts(canon_text, bible, acct)
    if _owned:
        user += ("\n\nWHAT IS ALREADY B's - sentences of ACCOUNT A that name B. Draw "
                 "the replacements from these; they are facts, not inventions:\n"
                 + "\n".join("- " + x for x in _owned))
    if note:
        user += "\n\n" + note
    _notes = [n for n in (continuity_identity(bible, acct, canon_text),
                          continuity_witness_brief(acct)) if n]
    if _notes:
        user = "\n\n".join(_notes) + "\n\n" + user
    return system, user


def continuity_pass(gen, texts: dict, verbose: bool = True, canon: str = "origin",
                    bible: dict | None = None) -> tuple:
    """Audit the family, rewrite what was stolen, audit again. Keep only improvements.

    The same discipline family_overlap_pass() uses, for the same reason: a rewrite is
    a model's opinion until something measures it. A repair is accepted only when
      * MOST of the flagged sentences are gone from the rewrite - more than half, and
        every last one when only one or two are left (continuity_fixed_most()), because
        demanding all of them at once threw away six fixes out of seven on 2026-10-24,
      * the account is still inside its word window: its band, or - for a draft
        forged OUTSIDE that band, which no in-place repair could reach - level with the
        length the draft already has (continuity_length_window()),
      * the local gates still pass (filler, commentary),
      * the rewrite is IN PLACE: it comes back with no more sentences than it went
        out with (continuity_in_place()), so a replacement can stand where a flagged
        sentence stood but no narration is invented - the live run of 2026-10-25 gave
        back all four counted copies, added three sentences, and lost the whole
        rewrite to the audit that read those three as the theft in new words, and
      * the counted copies did not rise, no narrator CLAIM was added
        (`continuity_claims()`), and the theft did not move into a text that reads
        WORSE than the draft did. A sentence the rewrite wrote and the audit quotes is
        a paraphrase, and since 2026-10-30 a paraphrase is measured rather than
        guessed: the rewrite is kept when a number that cannot move fell - a copied
        sentence given back, or a claim of A's stopped being asserted in B's own
        words - and refused when it moved the theft and gave NEITHER back. Before that
        rule, an account holding no counted copy could only be judged by the sample,
        and a rewrite that had restated four of the narrator's losses in its own voice
        was kept (2026-10-30, the nursing-home onlooker - since reverted).
        The churn is still refused outright: a rewrite that moved the theft and left
        MORE of it behind is the 4 -> 1 -> 3 of 2026-10-23.
        When there is nothing countable left - no copy and no claim - the sample is
        the only thing that can see a fault, and the old "reads no worse" rule stands.
    What is NOT a condition is "the audit count fell". The two audits are two samples of two
    texts - the same untouched draft came back 5, 3 and 7 - so a rewrite that gave back
    everything it was shown can be followed by an audit that samples three thefts the
    first one missed. That is exactly what happened live on 2026-10-24, and comparing
    the two numbers threw away a complete repair for a reason the rewrite never wrote.
    What the rewrite is held to is what can be seen in the text: which sentences it was
    handed, which are still there, and how many sentences it invented - and the counted
    copies, which are the one number that does not change its mind.
    A clean verdict costs a confirming audit on both sides (see continuity_audit()):
    "the rewrite is clean" is a sample too, and one that is taken twice.
    A rewrite refused for the first three reasons gets a retry with that reason
    attached, because that is a brief the model can act on. Three attempts, not two:
    a retry can only answer the failure it was told about, and the live run on
    2026-10-24 lost one attempt to a kept sentence and the next to a 558-word reply -
    two different causes, one per attempt. If the last attempt fails too, the draft
    stays and every attempt is recorded. The narrator's account is never rewritten:
    it is what the others are measured against.
    """
    audit = continuity_audit(gen, texts, verbose=verbose, canon=canon, bible=bible)
    found_before = sum(len(v.get("contradictions") or [])
                       for v in (audit.get("accounts") or {}).values())
    info: dict = {"applied": False, "ok": bool(audit.get("ok")),
                  "before": int(found_before), "after": int(found_before),
                  "passes": int(audit.get("passes") or 1),
                  "disagreed": bool(audit.get("disagreed")),
                  # The stable half of the count: how many narrator-only sentences the
                  # accounts hold word for word before and after. Unlike `before` and
                  # `after`, these two are not samples, so "reached zero" is answered
                  # by them and by nothing else.
                  "ownership_before": int((audit.get("ownership") or {})
                                          .get("total") or 0),
                  "ownership_after": int((audit.get("ownership") or {})
                                         .get("total") or 0),
                  # The other number that cannot move: the narrator's facts each account
                  # still asserts in its OWN words. A paraphrase leaves the copies at
                  # zero, so before 2026-10-30 no number could fall once a rewrite
                  # stopped copying, and "gave it back" and "said it softer" were
                  # indistinguishable. This is what tells them apart.
                  "claims_before": int((audit.get("claims") or {}).get("total") or 0),
                  "claims_after": int((audit.get("claims") or {}).get("total") or 0),
                  "repaired": {}, "candidates": {},
                  "calls": int(audit.get("calls") or 0),
                  "accounts": dict(audit.get("accounts") or {}),
                  "missed": list(audit.get("missed") or [])}
    if audit.get("ok"):
        return texts, info

    norm = lambda t: " ".join((t or "").split())
    # What each account claims of A's before anything is rewritten, counted from the
    # text. A rewrite is measured against this number, and one that adds to it is
    # refused before the second audit is paid for.
    claims_now = continuity_claims(texts, canon=canon)
    for acct in list(audit.get("missed") or []):
        found = (audit.get("accounts", {}).get(acct) or {}).get("contradictions") or []
        if not found:
            continue
        _acct_claims = ((claims_now.get("accounts") or {}).get(acct) or {})
        claim_now = int(_acct_claims.get("count") or 0)
        claim_now_quotes = {c.get("quote") for c in (_acct_claims.get("claims") or [])}
        lo, hi = word_band(acct)
        # The window THIS account's rewrite is held to. Its band where the draft meets
        # it, its own length where the draft never did - see continuity_length_window().
        window = continuity_length_window(acct, texts[acct])
        _draft_com = commentary_stats(texts[acct])
        note = ("MEASURED ON THE DRAFT: %d of its sentences (%.1f%%) are opinion, "
                "against a %.1f%% ceiling. That padding is already there and is not "
                "charged to your rewrite, but every NEW opinion or scenery sentence "
                "is. If the account is over the ceiling you may also turn those "
                "existing opinion sentences into facts."
                % (_draft_com["commentary_sentences"], _draft_com["commentary_pct"],
                   COMMENTARY_MAX_PCT))
        cand = ""
        ready = False
        attempts: list = []
        place: dict = {}                    # the sentence budget the last attempt kept
        # Three, for the reason in the docstring: each retry answers one refusal, and
        # the two live refusals of 2026-10-24 were for different reasons.
        for attempt in range(3):
            system, user = continuity_repair_prompts(texts[canon], canon, acct,
                                                     texts[acct], found, bible,
                                                     note=note)
            try:
                cand = gen.chat(system, user, max_tokens=2600,
                                tag="%s:continuity-repair" % acct)
            except Exception as exc:              # network, 429, empty reply
                attempts.append({"attempt": attempt + 1,
                                 "reason": "%s: %s"
                                 % (type(exc).__name__, str(exc)[:160])})
                # A call that never got an answer says nothing about the draft and
                # nothing about a rewrite, so it is recorded as an ERROR. Reporting it
                # as "refused" is how a dropped connection looked like the model
                # refusing to cooperate on 2026-10-23.
                info["error"] = "%s: %s" % (type(exc).__name__, str(exc)[:160])
                cand = ""
                break
            info["calls"] += 1
            cand = (cand or "").strip()
            words = len(cand.split())
            if not cand:
                note = ("THE LAST ATTEMPT WAS EMPTY. Return the full account as "
                        "prose.")
                attempts.append({"attempt": attempt + 1, "reason": "empty rewrite"})
                continue
            if not continuity_length_ok(window, words):
                if window["in_band"]:
                    note = ("THE LAST ATTEMPT WAS %d WORDS and the account must be "
                            "%d-%d. Keep every sentence that is not flagged, and "
                            "make each replacement roughly the length of the "
                            "sentence it replaces." % (words, lo, hi))
                    _why = "out of the %d-%d band" % (lo, hi)
                else:
                    # The account was forged outside its band, so the band is not a
                    # length it can be repaired INTO: reaching it would need the new
                    # sentences this repair is forbidden to write. It is held to its
                    # own length instead, and the note says so - the old note asked
                    # for "roughly the length of the sentence it replaces" while the
                    # band it also named demanded 74% more words, and the model obeyed
                    # neither consistently.
                    _wl, _wh = window["own"]
                    note = ("THE LAST ATTEMPT WAS %d WORDS. The account went out at %d "
                            "words and has to stay level with that (%d-%d); it was not "
                            "forged at the %d-%d band and must not be padded up to "
                            "it. Keep every sentence that is not flagged, and make "
                            "each replacement roughly the length of the sentence it "
                            "replaces."
                            % (words, window["draft"], _wl, _wh, lo, hi))
                    _why = ("out of the %d-%d window (level with the %d words it went "
                            "out with)" % (_wl, _wh, window["draft"]))
                attempts.append({"attempt": attempt + 1, "words": words,
                                 "reason": _why})
                continue
            kept = [c["quote"] for c in found if norm(c["quote"]) in norm(cand)]
            # Most of them given back is a repair worth auditing; most of them KEPT is
            # not. On 2026-10-24 the all-or-nothing rule here threw away a rewrite that
            # had given back six of seven, and the count never fell once.
            if kept and not continuity_fixed_most(len(found), len(kept)):
                note = ("THE LAST ATTEMPT KEPT %d OF %d FLAGGED SENTENCE(S), word for "
                        "word: %s. Give back at least %d of them - every one you "
                        "can - because the ones you keep are still somebody else's."
                        % (len(kept), len(found),
                           "; ".join('"%s"' % k for k in kept[:3]),
                           len(found) // 2 + 1))
                attempts.append({"attempt": attempt + 1, "words": words,
                                 "reason": "the rewrite still keeps %d of %d "
                                           "flagged sentence(s)"
                                           % (len(kept), len(found)),
                                 "kept": kept[:3]})
                continue
            com = commentary_stats(cand)
            new_fill = filler_added(texts[acct], cand)
            new_com = commentary_added(texts[acct], cand)
            if new_fill["count"] or new_com["count"]:
                _pad = (new_com["sentences"] or []) + (new_fill["sentences"] or [])
                note = ("THE LAST ATTEMPT ADDED PADDING - %d sentence(s) that are "
                        "opinion or scenery and were not in the draft: %s. Replace "
                        "the borrowed sentences with things B DID, SAID, WAS TOLD, "
                        "PAID or LOST - with a number, a name or a quoted line in "
                        "them - not with how B felt about it."
                        % (len(_pad), "; ".join('"%s"' % p[:110] for p in _pad[:4])))
                attempts.append({"attempt": attempt + 1, "words": words,
                                 "reason": "the rewrite adds padding: %d new "
                                           "opinion/scenery sentence(s)"
                                           % len(_pad),
                                 "padding": _pad[:4]})
                continue
            # In place, or not a repair. This is the gate the live run of 2026-10-25
            # needed and did not have: the rewrite gave back all four counted copies
            # and wrote three sentences that were nowhere in the draft, so the second
            # audit read those three as the stolen facts in new words and the whole
            # answer was thrown away. A new sentence is where a borrowed life goes to
            # hide, so the sentence budget is enforced here - before the call is paid
            # for a second audit - and the refusal names the sentences to take out.
            place = continuity_in_place(cand, texts[acct])
            if not place["ok"]:
                _add = place["added"][:4]
                note = ("THE LAST ATTEMPT CAME BACK %d SENTENCE(S) LONGER THAN THE "
                        "DRAFT, and these are the sentences it added: %s. Rewrite IN "
                        "PLACE: ACCOUNT B went out with %d sentences and has to come "
                        "back with no more. Replace each flagged sentence with exactly "
                        "ONE sentence - do not split one into two, do not add a "
                        "sentence for rhythm, scenery or explanation. Take the extra "
                        "sentence(s) out; the facts in them are already in ACCOUNT A."
                        % (place["over"],
                           "; ".join('"%s"' % a[:110] for a in _add) or "-",
                           len(split_sentences(texts[acct]))))
                attempts.append({"attempt": attempt + 1, "words": words,
                                 "reason": "the rewrite came back %d sentence(s) "
                                           "longer than the draft" % place["over"],
                                 "added": place["added"][:4]})
                continue
            # The claims the rewrite itself makes, counted from the text it wrote. A
            # replacement that restates A's fact in other words is the same theft with
            # different words, and this is knowable without spending a model call - so
            # the attempt is refused here, with the sentences named, rather than being
            # sent to an audit that may happen to sample nothing.
            _cand_claims = continuity_claims(dict(texts, **{acct: cand}), canon=canon)
            cand_claim = int((((_cand_claims.get("accounts") or {}).get(acct) or {})
                              .get("count")) or 0)
            if cand_claim > claim_now:
                _new_claims = [c["quote"] for c in
                               (((_cand_claims.get("accounts") or {}).get(acct) or {})
                                .get("claims") or [])
                               if c.get("quote") not in claim_now_quotes]
                note = ("THE LAST ATTEMPT MAKES %d MORE OF ACCOUNT A's CLAIMS THAN THE "
                        "DRAFT DID, restated in its own words: %s. A paraphrase is the "
                        "same theft in different words, not a repair. Replace it with "
                        "something B's own account can support - what B did, said, was "
                        "told, paid or lost - and do not put A's fact another way."
                        % (cand_claim - claim_now,
                           "; ".join('"%s"' % s[:110] for s in _new_claims[:4])
                           or "-"))
                attempts.append({"attempt": attempt + 1, "words": words,
                                 "reason": "the rewrite makes %d of ACCOUNT A's "
                                           "claim(s) in other words (%d -> %d)"
                                           % (cand_claim, claim_now, cand_claim),
                                 "claims": _new_claims[:4]})
                continue
            ready = True
            break                                  # structurally acceptable

        _kept_final = [c["quote"] for c in found
                       if norm(c["quote"]) in norm(cand)]
        if not ready or not cand or not continuity_length_ok(window, len(cand.split())) \
                or not continuity_fixed_most(len(found), len(_kept_final)):
            info["repaired"][acct] = {"accepted": False, "attempts": attempts,
                                      "reason": attempts[-1]["reason"] if attempts
                                      else "no rewrite"}
            if cand and cand != texts[acct]:
                info["candidates"][acct] = cand
            if info.get("error"):
                info["repaired"][acct]["reason"] = info["error"]
            if verbose:
                for a in attempts:
                    print("      \u21bb %s, attempt %d: %s - kept the draft"
                          % (acct, a["attempt"], a["reason"]))
            continue

        trial = dict(texts)
        trial[acct] = cand
        after = continuity_audit(gen, trial, verbose=False, canon=canon, bible=bible)
        info["calls"] += int(after.get("calls") or 0)
        left = len((after.get("accounts", {}).get(acct) or {})
                   .get("contradictions") or [])
        # What the second audit still quotes, so a refusal is a diagnosis and not a
        # number. The quotes are checked against the rewrite by continuity_audit, so
        # these are sentences that really are in the candidate.
        still = [str(c.get("quote", "")) for c in
                 ((after.get("accounts", {}).get(acct) or {})
                  .get("contradictions") or []) if c.get("quote")]
        # A contradiction the draft never had was written by this rewrite, so the
        # theft changed hands instead of being given back - which on 2026-10-23 took
        # the family 4 -> 1 -> 3, every "improvement" handing the borrowed event to a
        # different sentence. It is measured, and then weighed against how the account
        # now reads, rather than obeyed.
        moved = continuity_moved(still, texts[acct])
        # The count that cannot move decides what a sample may not. A rewrite that
        # gave back COUNTED copies is a repair even when the confirming audit names new
        # sentences, because those names are its own replacements: on 2026-10-25 the
        # audit read three replacements as the stolen facts in new words, `moved` alone
        # refused the only rewrite that had taken the count from 4 to 0, and the family
        # stayed exactly as broken as before. The sentence budget above is what bounds
        # those replacements now, so `moved` only refuses a rewrite that gave nothing
        # back and handed the theft to a sentence instead.
        own_now = int((continuity_ownership(texts, canon=canon).get("total")) or 0)
        own_next = int((after.get("ownership") or {}).get("total") or 0)
        # The claims of A's this account still makes, in any words, before and after.
        # Counted from the trial text rather than taken from the audit: it is the same
        # number either way and this way nothing sampled can change it.
        _trial_claims = continuity_claims(trial, canon=canon)
        claim_next = int((((_trial_claims.get("accounts") or {}).get(acct) or {})
                          .get("count")) or 0)
        # A number that cannot move got smaller: a copied sentence was given back, or a
        # fact of the narrator's stopped being asserted in B's own words. Both are
        # counted for THIS account, because that is the only text this rewrite can
        # change - a copy held by the family's other account is not this rewrite's to
        # give back, and holding it against one would refuse every rewrite of a family
        # whose second account is the broken one.
        _own_acct_now = int(((continuity_ownership(texts, canon=canon)
                              .get("accounts") or {}).get(acct) or {}).get("count") or 0)
        _own_acct_next = int(((after.get("ownership") or {}).get("accounts") or {})
                             .get(acct, {}).get("count") or 0)
        own_fell, claim_fell = _own_acct_next < _own_acct_now, claim_next < claim_now
        fell = own_fell or claim_fell
        # Is there anything left that can be measured? If there is, a sample may not
        # overrule it - that is the whole point of counting claims. If there is not,
        # the audit is the only thing left that can see a fault, and the old rule stands.
        measurable = bool(claim_now or _own_acct_now)
        # Said the same thing in softer words, which since 2026-10-30 is what this is:
        # the second audit names sentences the draft never had, and the account reads no
        # worse than it did. BEFORE 2026-10-30 that was enough on its own, because with
        # the copies at zero no number could fall - and it kept a rewrite that had moved
        # four of the narrator's losses into the onlooker's own phrasing. Now it is only
        # a description of the situation: to be KEPT, a rewrite that moved the theft has
        # to have given something back that can be counted, or there has to be nothing
        # countable left.
        softened = bool(moved) and left <= len(found)
        churn = bool(moved) and not softened
        accepted = (own_next <= own_now and claim_next <= claim_now and not churn
                    and (fell or not moved or (softened and not measurable)))
        _final_com = commentary_stats(cand)
        reason = ""
        if not accepted and churn:
            reason = ("the rewrite moved the theft to %d sentence(s) the draft never "
                      "had and left the account reading worse: %d contradiction(s) "
                      "found in the draft, %d in the rewrite"
                      % (len(moved), len(found), left))
        elif not accepted and moved:
            reason = ("the rewrite moved the theft into %d sentence(s) the draft never "
                      "had and still makes %d of ACCOUNT A's claim(s) in other words "
                      "(%d before, %d after) - a paraphrase is not a repair"
                      % (len(moved), claim_next, claim_now, claim_next))
        elif not accepted and claim_next > claim_now:
            reason = ("the rewrite makes %d narrator claim(s) the draft did not "
                      "(%d -> %d)" % (claim_next - claim_now, claim_now, claim_next))
        elif not accepted and own_next > own_now:
            reason = ("the rewrite added %d narrator-only sentence(s) the draft did "
                      "not have (the count rose %d -> %d)"
                      % (own_next - own_now, own_now, own_next))
        info["repaired"][acct] = {"accepted": accepted, "words": len(cand.split()),
                                  # The window the rewrite was held to, so a refusal on
                                  # length is a number the reader can check.
                                  "window": (list(window["band"]) if window["in_band"]
                                             else list(window["own"])),
                                  "before": len(found), "after": left,
                                  # What the rewrite gave back and what it kept, in
                                  # sentences: a partial repair is only honest if the
                                  # ones left behind are on the record.
                                  "fixed": len(found) - len(_kept_final),
                                  "kept": _kept_final,
                                  "commentary_pct": _final_com["commentary_pct"],
                                  "still_over_commentary":
                                      _final_com["commentary_pct"] > COMMENTARY_MAX_PCT,
                                  "attempts": attempts, "still": still,
                                  # `softened`: the audit quotes are sentences this
                                  # rewrite wrote, and the account still reads no worse
                                  # than it did. That is a paraphrase kept, not a theft
                                  # waved through, and the verdict says which it was.
                                  "moved": moved, "softened": softened,
                                  "reason": reason,
                                  # The counted copies on both sides of just this
                                  # rewrite, and the sentence budget it came back in.
                                  "ownership_before": own_now,
                                  "ownership_after": own_next,
                                  # The claims on both sides of just this rewrite, and
                                  # the narrator sentences still claimed, so a refusal
                                  # on "a paraphrase is not a repair" names them.
                                  "claims_before": claim_now,
                                  "claims_after": claim_next,
                                  "still_claims": [c.get("quote") for c in
                                                   (((_trial_claims.get("accounts") or {})
                                                     .get(acct) or {}).get("claims") or [])],
                                  "in_place": place["ok"] if place else True,
                                  "added": (place or {}).get("added") or []}
        if not accepted and cand != texts[acct]:
            # Cleared every local gate and was still thrown away. Keeping it is the
            # only way to answer "which sentences did it keep, and were they worth
            # the call" - the question the structural branches already answer.
            info["candidates"][acct] = cand
        if accepted:
            texts = trial
            audit = after
            info["applied"] = True
            if verbose:
                # Not "before -> after": a round can be real progress and still leave the
                # next audit counting more, because every audit is a fresh sample. The
                # line says what the rewrite DID and what the audit now finds, which is
                # the honest pair - on 2026-10-24 the live log read "repaired: 1 -> 3".
                print("      \u2702\ufe0f  %s: %d sentence(s) given back, the audit now "
                      "finds %d (was %d) - %d words, counted copies %d -> %d, claims "
                      "%d -> %d%s"
                      % (acct, len(found) - len(_kept_final), left, len(found),
                         len(cand.split()), own_now, own_next, claim_now, claim_next,
                         ", %d still in place" % len(_kept_final)
                         if _kept_final else ""))
                if moved:
                    # Said out loud, because it is the reason this rewrite is kept: the
                    # audit names sentences the draft never had, and either the counted
                    # copies fell anyway or the account reads no worse for them.
                    print("         kept anyway: %d audit quote(s) are sentences this "
                          "rewrite wrote - %s"
                          % (len(moved),
                             "it gave the counted copies back" if fell else
                             "the account reads no worse (%d contradiction(s) before, "
                             "%d after)" % (len(found), left)))
        elif verbose:
            if churn:
                print("      \u21bb %s: the theft moved into %d sentence(s) the draft "
                      "never had and the account reads worse (%d -> %d) - kept the "
                      "draft" % (acct, len(moved), len(found), left))
            elif moved:
                print("      \u21bb %s: the theft moved into %d sentence(s) the draft "
                      "never had and %d of ACCOUNT A's claim(s) are still asserted "
                      "in other words (%d -> %d) - kept the draft"
                      % (acct, len(moved), claim_next, claim_now, claim_next))
            else:
                print("      \u21bb %s: rewrite still contradicts on %d "
                      "sentence(s) - kept the draft" % (acct, left))
            for q in still[:3]:
                print("         still: \"%s\"" % q[:110])
            for q in [c.get("quote") for c in
                      (((_trial_claims.get("accounts") or {}).get(acct) or {})
                       .get("claims") or []) if c.get("quote")][:2]:
                print("         still claimed in other words: \"%s\"" % q[:110])

    info["accounts"] = dict(audit.get("accounts") or {})
    info["missed"] = list(audit.get("missed") or [])
    info["after"] = sum(len(v.get("contradictions") or [])
                        for v in info["accounts"].values())
    info["ok"] = bool(audit.get("ok"))
    info["passes"] = int(audit.get("passes") or 1)
    info["disagreed"] = bool(audit.get("disagreed"))
    info["ownership_after"] = int((continuity_ownership(texts, canon=canon)
                                   .get("total")) or 0)
    info["claims_after"] = int((continuity_claims(texts, canon=canon)
                                .get("total")) or 0)
    if verbose:
        if info["ok"]:
            print("      \u2705 continuity: every account agrees with the narrator")
        for line in continuity_brief({"accounts": info["accounts"]}):
            print("      \U0001f6a9 continuity: " + line)
    return texts, info


def continuity_repair_rounds(gen, texts: dict, verbose: bool = True,
                             canon: str = "origin", bible: dict | None = None,
                             rounds: int = 3) -> tuple:
    """Repair, re-audit, repair what is left - until the audit is clean.

    One call rarely clears four thefts. The live repair of the broken family on
    2026-10-23 removed one of four, which is why a single strict pass wrote nothing
    at all. Each round is a full `continuity_pass()` - audit, rewrite, audit - and a
    round is kept when it changed an account, so every round gives something back.
    Progress is NOT the count falling: every round audits afresh, and a fresh sample
    can be higher than the last one while the family is getting better. The loop stops
    on a clean audit, on a round that changed nothing, or after `rounds`.

    The verdict is the LAST audit, not the first: `ok` is true only when every
    account agrees with the narrator at the end, and only when a second audit of that
    same text agrees there is nothing to find. A family that still contradicts is
    reported with the sentences it still contradicts on.
    """
    info: dict = {"applied": False, "ok": False, "before": 0, "after": 0,
                  "passes": 0, "disagreed": False,
                  "ownership_before": 0, "ownership_after": 0,
                  "claims_before": 0, "claims_after": 0,
                  "repaired": {}, "calls": 0, "accounts": {}, "missed": [],
                  "history": [], "candidates": {}}
    cur = dict(texts)
    start = 0
    for rnd in range(1, max(1, rounds) + 1):
        cur, one = continuity_pass(gen, cur, verbose=verbose, canon=canon,
                                   bible=bible)
        info["calls"] += int(one.get("calls") or 0)
        if rnd == 1:
            start = int(one.get("before") or 0)
            info["before"] = start
            info["ownership_before"] = int(one.get("ownership_before") or 0)
            info["claims_before"] = int(one.get("claims_before") or 0)
        info["history"].append({"round": rnd,
                                "before": int(one.get("before") or 0),
                                "after": int(one.get("after") or 0),
                                "own_before": int(one.get("ownership_before") or 0),
                                "own_after": int(one.get("ownership_after") or 0),
                                "claim_before": int(one.get("claims_before") or 0),
                                "claim_after": int(one.get("claims_after") or 0),
                                "applied": bool(one.get("applied"))})
        # Every account's outcome is kept, refused or not: a refusal is the only
        # record of why the draft could not be fixed (which sentence survived, which
        # gate refused it), and dropping it left the CLI reporting "refused" with an
        # empty detail - the question the candidate dump exists to answer.
        for acct, rec in (one.get("repaired") or {}).items():
            if rec.get("accepted") or not (info["repaired"].get(acct) or {}).get("accepted"):
                info["repaired"][acct] = rec
        # A rejected rewrite is kept for inspection, and it has to survive the round
        # wrapper or the caller can never write it down: it was collected per pass and
        # silently dropped here.
        for acct, body in (one.get("candidates") or {}).items():
            info["candidates"].setdefault(acct, body)
        info["accounts"] = dict(one.get("accounts") or {})
        info["missed"] = list(one.get("missed") or [])
        info["after"] = int(one.get("after") or 0)
        info["applied"] = bool(info["applied"] or one.get("applied"))
        info["ok"] = bool(one.get("ok"))
        info["passes"] = int(one.get("passes") or 1)
        info["disagreed"] = bool(one.get("disagreed"))
        info["ownership_after"] = int(one.get("ownership_after") or 0)
        info["claims_after"] = int(one.get("claims_after") or 0)
        if one.get("error"):
            info["error"] = one["error"]
        # Progress is a round that actually changed an account, not a count that fell:
        # the count is a fresh sample every round, so it can rise while the family is
        # getting better. A round that changed nothing ends the loop.
        if info["ok"] or not one.get("applied"):
            break
    if verbose:
        if info["ok"]:
            print("      continuity: clean after %d round(s), %d call(s)"
                  % (len(info["history"]), info["calls"]))
        else:
            print("      continuity: %d contradiction(s) left after %d round(s)"
                  % (info["after"], len(info["history"])))
        print("      continuity: narrator-only sentences held word for word: %d -> %d "
              "(counted from the text, not sampled)"
              % (info["ownership_before"], info["ownership_after"]))
        print("      continuity: narrator claims still asserted in other words: %d -> %d "
              "(counted from the text, not sampled)"
              % (info["claims_before"], info["claims_after"]))
    return cur, info


# ---------------------------------------------------------------------------
# drift: did the draft land where the mined card aimed?
# ---------------------------------------------------------------------------
# The card is a target; this measures the shot. Nothing here repairs anything - the audit
# and the repair pass do that, and the closing-question rule is enforced there. This only
# reports, so a family that missed the vibe is visible in the batch report, in
# run_report.json and in the index, instead of only being noticeable in the prose.
#
# The tense markers are duplicated in vibe_miner.py on purpose: the miner is local-only
# tooling and has to keep working without the forge, and its selftest asserts the two agree.
TENSE_PAST_MARKERS = (
    r"\b(?:i|she|he|they|we|it)\s+(?:was|were)\b",
    r"\b(?:i|she|he|they|we)\s+(?:said|told|asked|knew|thought|went|took|gave|made|saw|"
    r"felt|came|found|left|got|had)\b",
    r"\b(?:she|he|they|it)\s+(?:would|could|did|had)\b",
)
TENSE_PRESENT_MARKERS = (
    r"\b(?:i|she|he|they|we|it)\s+(?:am|is|are)\b",
    r"\b(?:i|she|he|they|we)\s+(?:say|says|tell|tells|ask|asks|know|knows|think|thinks|"
    r"go|goes|take|takes|give|gives|make|makes|see|sees|feel|feels|come|comes|find|finds|"
    r"leave|leaves|get|gets|have|has)\b",
)

_CARD_RATE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*per\s*100", re.I)
_CARD_MEDIAN_RE = re.compile(r"median\s+(\d+)\s+words", re.I)
CARD_STOCK_CAP = 2          # the micro-hook rule: at most two written hook lines


def tense_balance(text: str) -> tuple:
    """(past markers, present markers) - enough to say which tense the prose is in."""
    low = (text or "").lower()
    return (sum(len(re.findall(p, low)) for p in TENSE_PAST_MARKERS),
            sum(len(re.findall(p, low)) for p in TENSE_PRESENT_MARKERS))


def _card_number(card: dict | None, key: str, pattern) -> float | None:
    m = re.search(pattern, str((card or {}).get(key) or ""))
    return float(m.group(1)) if m else None


def card_drift(text: str, card: dict | None, tag: str = "",
               arch: dict | None = None) -> dict:
    """Measure one finished account against the card its prompt aimed at."""
    a = audit_text(text)
    words = a.get("words") or 0
    questions = (text or "").count("?")
    per100 = (questions / words * 100) if words else 0.0
    median = a.get("median_words_per_sentence") or 0
    past, present = tense_balance(text)
    q_target = (_card_number(card, "question_rate", _CARD_RATE_RE)
                or _card_number(card, "hook_density", _CARD_RATE_RE))
    m_target = _card_number(card, "sentence_length", _CARD_MEDIAN_RE)
    required = _question_tagged(tag, arch)
    flags: list = []

    # The question rate is a vibe measure with no rule behind it, and one story swings hard,
    # so the band is deliberately wide: only a large miss is called drift.
    if q_target and words >= 120:
        low, high = q_target * 0.5, q_target * 1.75
        if per100 < low:
            flags.append("questions are sparse (%.2f per 100 words against the card's %.2f)"
                         % (per100, q_target))
        elif per100 > high:
            flags.append("questions are heavy (%.2f per 100 words against the card's %.2f)"
                         % (per100, q_target))

    # The band is the enforced rule; the card's own median is a softer comparison, and a
    # per-story median moves by a word or two on its own, so it takes 4 to be worth saying.
    if median and not RHYTHM_SOFT_MIN <= median <= RHYTHM_HARD_MAX:
        flags.append("sentence median %d is outside the %d-%d band"
                     % (median, RHYTHM_SOFT_MIN, RHYTHM_HARD_MAX))
    elif median and m_target and abs(median - m_target) >= 4:
        flags.append("sentence median %d is %d words from the card's %d"
                     % (median, abs(median - m_target), int(m_target)))

    if (past + present) >= 6 and present > past * 1.5:
        flags.append("present-tense phrasing outnumbers past (%d against %d)"
                     % (present, past))
    if required and not a.get("has_closing_question"):
        flags.append("no closing question (required for this account)")
    if closes_on_statement(arch) and a.get("has_closing_question"):
        # The other direction. A shape that lands flat has a fault HERE if a question
        # appears: its narrator asking for the verdict is the ending the shape exists to
        # avoid, so the drift report has to name it rather than pass it.
        flags.append("closes on a question, and this shape lands on a statement")
    if (a.get("stock_phrase_total") or 0) > CARD_STOCK_CAP:
        flags.append("%d stock hook phrase(s) against a cap of %d"
                     % (a["stock_phrase_total"], CARD_STOCK_CAP))
    if a.get("machine_dates"):
        flags.append("%d machine date(s) - spell dates in words, the narrator reads "
                     "02/10 as \"zero two ten\" (%s)"
                     % (a["machine_dates"],
                        ", ".join(a.get("machine_date_examples") or [])))
    return {
        "words": words,
        "questions": questions,
        "questions_per_100": round(per100, 2),
        "question_target_per_100": q_target,
        "sentence_median": median,
        "sentence_target": int(m_target) if m_target else None,
        "tense": "present" if present > past else "past",
        "past_markers": past,
        "present_markers": present,
        "closing_question_required": required,
        "closing_question": bool(a.get("has_closing_question")),
        "stock_phrases": a.get("stock_phrase_total"),
        "machine_dates": a.get("machine_dates") or 0,
        "flags": flags,
        "clean": not flags,
    }


def drift_lines(d: dict) -> list:
    """The drift report as short printable lines - one per measure."""
    if not d:
        return []
    q = ("questions %d (%.2f/100%s)"
         % (d.get("questions") or 0, d.get("questions_per_100") or 0.0,
            ", card %.2f" % d["question_target_per_100"]
            if d.get("question_target_per_100") else ""))
    s = ("sentences median %s%s"
         % (d.get("sentence_median") or "?",
            ", card %s" % d["sentence_target"] if d.get("sentence_target") else ""))
    t = ("tense %s (%d past : %d present)"
         % (d.get("tense") or "?", d.get("past_markers") or 0,
            d.get("present_markers") or 0))
    out = [q, s, t]
    if d.get("machine_dates"):
        out.append("machine dates %d (spell them in words)" % d["machine_dates"])
    if d.get("closing_question_required"):
        out.append("closing question %s" % ("yes" if d.get("closing_question") else "MISSING"))
    return out


# ---------------------------------------------------------------------------
# arc verification
# ---------------------------------------------------------------------------
# A model saying "the climax is at 62%" is not evidence. So the critic quotes the
# three turning points and this code finds each quote in the finished draft and
# measures where it actually sits, by cumulative word position. A quote that cannot
# be located is reported as UNVERIFIED rather than passed, because an unverifiable
# claim and a true one look identical in a report.
ARC_CLIMAX_MIN_PCT = 60.0     # where the peak should land, as a share of the story
ARC_CLIMAX_MAX_PCT = 85.0
ARC_HOOK_MAX_PCT = 20.0       # the setup has to be done early
_ARC_FUZZY_MIN = 0.60         # token overlap accepted for a lightly paraphrased quote
ARC_LOCATOR_MAX_TOKENS = 1500  # the answer is 4 quoted lines; the rest is
                               # reasoning, and a grant it can eat whole returns
                               # an empty reply and burns the call (measured: 900
                               # failed on the first real draft, 1500 holds)
ARC_REPAIR_MAX_TOKENS = 3200   # a whole story plus its own four quotes
ARC_QUOTE_KEYS = ("setup_end", "public_beat", "turn", "landing")
# How many rewrites one out-of-band family may buy. Two is the default because the
# second is told why the first was refused; on a pool that can only fund one call per
# ten minutes, (1,) makes each attempt its own process.
ARC_REPAIR_ATTEMPTS = (1, 2)


def _norm_quote(s: str) -> str:
    s = (s or "").strip()
    for a, b in (("\u201c", '"'), ("\u201d", '"'), ("\u2019", "'"), ("\u2018", "'")):
        s = s.replace(a, b)
    return re.sub(r"\s+", " ", s).strip(' "\'.,;:!?')


def _quote_tokens(s: str) -> set:
    return {w for w in re.findall(r"[a-z']{3,}", s.lower())}


def _locate_quote(quote: str, sentences: list, cum_end: list, total: int):
    """Where a quoted line really sits, as a percentage of the whole draft."""
    q = _norm_quote(quote)
    if not q or total <= 0:
        return None, "empty quote"
    # A snippet this short matches by substring almost anywhere, so it would "verify" a
    # landmark wherever the search happened to start. Measured: the single letter "y"
    # located a peak at 9.4% of a real draft. A landmark quote is a sentence.
    if len(q) < 12 and len(q.split()) < 3:
        return None, "quote too short to locate"
    for i, s in enumerate(sentences):
        ns = _norm_quote(s)
        if ns and (ns == q or q in ns or (len(ns) > 25 and ns in q)):
            return cum_end[i] / total * 100.0, "exact"
    qt = _quote_tokens(q)
    best, best_i = 0.0, -1
    for i, s in enumerate(sentences):
        st = _quote_tokens(s)
        if not st or not qt:
            continue
        overlap = len(st & qt) / len(st | qt)
        if overlap > best:
            best, best_i = overlap, i
    if best >= _ARC_FUZZY_MIN:
        return cum_end[best_i] / total * 100.0, "fuzzy %.2f" % best
    return None, "not found (best overlap %.2f)" % best


def locate_quote_in(text: str, quote: str):
    """Where a quoted line sits in a draft, as a percentage of that draft's words."""
    sentences = split_sentences(text or "")
    cum, run = [], 0
    for s in sentences:
        run += len(s.split())
        cum.append(run)
    return _locate_quote(quote, sentences, cum, cum[-1] if cum else 0)


def _arc_map(quotes: dict) -> dict:
    """The locator's four fields onto the three arc_report already knows.

    THE PEAK IS THE TURN. The band is measured where the concrete evidence lands and the
    story turns back in the narrator's favour: that is the moment the audience is waiting
    for, and it is what "the climax" means for a story that ends in vindication. The
    powerlessness beat is the story's LOW point - it is located and reported beside the
    peak, and the band is never measured on it.

    This mapping used to read `public_beat`, which put the two halves of one check at
    odds. On a live family the arc stage read "peak 51.9%, TOO EARLY" and spent three
    calls trying to repair the draft while the critic read the same text at 81.4%
    (verified, in band). The critic was right: the turn sits at 81.6% by hand-count.
    """
    q = quotes or {}
    return {"hook_end_quote": q.get("setup_end", ""),
            "climax_quote": q.get("turn", ""),
            "landing_quote": q.get("landing", "")}


def arc_shape_ok(arc: dict) -> bool:
    """Is the measured shape inside the spec? Verification first, then the band.

    A draft whose quotes could not be located is NOT in shape: `climax_in_band` is None
    there, and treating "unmeasured" as "fine" is the failure this whole stage exists to
    stop.
    """
    a = arc or {}
    return bool(a.get("verified") and a.get("climax_in_band") is True
                and a.get("hook_early") is True
                and a.get("landing_after_climax") is True)


def arc_accept_ok(arc: dict) -> bool:
    """Whether a rewritten draft is good enough to replace the original.

    Stricter than "verified" and looser than arc_shape_ok(). The PEAK is the thing the
    spec is emphatic about ("around 60-85% through, never earlier") and the landing must
    follow it. The setup's own cap is NOT part of acceptance, because a draft can be
    unable to satisfy both by cutting: on the family that exposed this, the setup ends at
    36.7% of 501 words, and no deletion can bring that under 20% without removing the
    story. Where the two conflict the peak wins, and the setup is reported.
    """
    a = arc or {}
    return bool(a.get("verified") and a.get("climax_in_band") is True
                and a.get("landing_after_climax") is True)


def arc_brief(arc: dict, humiliation: float | None = None) -> str:
    """One line describing the measured shape, with the peak's verdict.

    The PEAK is the turn - where the evidence lands and the story reverses - and the band
    is measured on it. `humiliation` is the powerlessness beat, the story's low point:
    printed beside the peak because the shape cannot be read without it, and never banded.
    """
    pos = (arc or {}).get("positions") or {}

    def pc(key: str) -> str:
        v = pos.get(key)
        return "unverified" if v is None else "%.1f%%" % v

    peak = pos.get("climax")
    if (arc or {}).get("verified") and arc.get("climax_in_band"):
        verdict = "peak in band"
    elif peak is None:
        verdict = "peak unverified"
    elif peak < ARC_CLIMAX_MIN_PCT:
        verdict = "peak TOO EARLY"
    else:
        verdict = "peak TOO LATE"
    low = "" if humiliation is None else " / humiliation %.1f%%" % humiliation
    return ("setup %s / peak %s%s / landing %s - %s (band %.0f-%.0f%%)"
            % (pc("hook_end"), pc("climax"), low,
               pc("landing"), verdict, ARC_CLIMAX_MIN_PCT, ARC_CLIMAX_MAX_PCT))


def arc_locator_prompts(origin: str) -> tuple[str, str]:
    """Ask ONLY where the turning points are. The reply is quotes, not a judgement.

    Each quote is then searched for in the draft and the position is computed from the
    draft's own words, so a confident wrong answer is reported as unverified rather than
    believed.
    """
    system = f"""You locate the turning points of a first-person spoken story. You do \
not edit it, score it, or summarise it. You quote lines that are ALREADY IN IT, copied \
character for character with their punctuation, because each quote is then searched for \
in the text: a quote that cannot be found is reported as UNVERIFIED rather than passed.

Quote these four, each as ONE sentence of the draft:
- setup_end: the LAST sentence that is still setup - who the narrator was, what they \
stood to lose, and the wrong in motion - before the escalation proper begins.
- public_beat: the powerlessness beat, where the wrong is done in front of others and \
the narrator is humiliated. This is the story's LOW POINT - the worst it gets - and it \
is NOT the peak.
- turn: the sentence where the concrete evidence lands and the story turns back in the \
narrator's favour. THIS IS THE PEAK OF THE STORY, and it is what the shape is measured \
against.
- landing: the FIRST sentence of the ending that follows the turn.

Choose the sentences that actually do these jobs in THIS draft. Do not choose them by \
where you think they ought to be, and do not paraphrase.

Reply with ONE JSON object, no prose and no markdown fence:
{{"setup_end": "quote", "public_beat": "quote", "turn": "quote", "landing": "quote"}}"""
    return system, "The draft:\n\n" + (origin or "")


ARC_REPLY_MARKER = "===ARC==="


def split_arc_reply(raw: str) -> tuple[str, dict]:
    """A rewritten story and its quoted turning points, out of one reply.

    The story is NOT carried inside JSON. A 500-word narration wrapped in a JSON string
    is the shape that gets truncated - the one live attempt returned 155 characters whose
    "story" was empty - so the story comes back as prose and the four quotes as a small
    object after a marker line, where nothing large has to survive string escaping.

    A reply that arrives as a bare JSON object is still parsed (a quotes-only answer is
    refused for its missing story, not for its shape), and a reply with no marker at all
    is treated as story-only, so its quotes are reported unverified rather than invented.
    """
    t = (raw or "").strip()
    if not t:
        return "", {}
    body, tail = t, ""
    if ARC_REPLY_MARKER in t:
        body, tail = t.split(ARC_REPLY_MARKER, 1)
    elif t.lstrip().startswith("{"):
        body, tail = "", t
    quotes: dict = {}
    if tail.strip():
        try:
            obj = extract_json(tail)
            if isinstance(obj, dict):
                quotes = obj
        except ValueError:
            quotes = {}
    story = body.strip()
    if story.startswith("```"):
        story = re.sub(r"^```[a-zA-Z]*\s*", "", story)
        story = re.sub(r"\s*```$", "", story).strip()
    if not story and quotes:
        story = str(quotes.pop("story", "") or "").strip()
    if isinstance(quotes.get("arc"), dict):
        # The old contract nested the quotes under "arc"; a reply that still arrives that
        # way parses to the same thing as the marked form.
        quotes = quotes["arc"]
    return story, quotes


ARC_CUT_MAX_TOKENS = 2200   # the ANSWER is a few sentence numbers; the reasoning
                            # is what needs the room. Measured: at 1300 the live cut
                            # call returned an empty JSON object, and the client's own
                            # escalation spent a second call on the same question.


def arc_cut_prompts(origin: str, arc: dict, low_beat: float | None = None,
                    anchors: set | None = None, prior: str = "",
                    low_quote: str = "") -> tuple[str, str]:
    """Ask for sentences to DELETE. Not for a rewritten story.

    MEASURED: asked to rewrite the draft, the model halved it and lost six anchors, and on
    two attempts it refused outright. A cut list is a small answer, and deleting a sentence
    cannot reword a fact.
    """
    words = len((origin or "").split())
    pos = (arc or {}).get("positions") or {}
    hook, peak, landing = pos.get("hook_end"), pos.get("climax"), pos.get("landing")
    aim_pct = (ARC_CLIMAX_MIN_PCT + ARC_CLIMAX_MAX_PCT) / 2.0
    min_words, max_words = round(0.70 * words), round(1.30 * words)
    peak_word = None if peak is None else round(peak / 100.0 * words)
    after_words = None if peak_word is None else words - peak_word

    # The live run refused to name a single sentence and said exactly why: "Unable to
    # locate sentences to delete without the story text provided." The prompt carried the
    # shape, the arithmetic and the reply contract, but never the story itself. The
    # sentences are numbered, because a number cannot be mis-copied and a quote can.
    numbered = "\n".join("%d. %s" % (i + 1, s)
                         for i, s in enumerate(split_sentences(origin or "")))
    # MEASURED DEAD END. On F1 the cuts that DO reach the band also delete the sentence the
    # turn lands on, so every one of them is refused: the prompt protected the anchors and
    # the closing question and never mentioned the turn.
    # The peak is the turn now, so the landmark this line protects is the other one: the
    # powerlessness beat, which is the low point the story is built around. It is worth
    # protecting for the same reason the turn was - a cut that deletes the low point
    # reaches the band by removing the story.
    turn_line = ""
    if low_quote.strip():
        turn_line = ("- never name the powerlessness beat, the story's low point, %s: %r\n"
                     % ("unmeasured" if low_beat is None else "%.1f%%" % low_beat,
                        low_quote.strip()[:120]))

    def pc(value) -> str:
        return "unmeasured" if value is None else "%.1f%%" % value

    if peak is not None and peak < ARC_CLIMAX_MIN_PCT:
        aim = ("The peak is TOO EARLY because too much story comes AFTER it. %s words sit "
               "behind the peak, and they are what pushes it forward. Delete sentences "
               "from the AFTERMATH: the part between the peak and the ending. Keep the "
               "peak itself, keep what leads up to it, and do not touch the ending or "
               "the closing question."
               % ("About %d" % after_words if after_words is not None else "Many"))
    elif peak is not None and peak > ARC_CLIMAX_MAX_PCT:
        aim = ("The peak is TOO LATE because the climb in front of it is too long. Delete "
               "sentences from the ESCALATION that leads up to the peak - the build-up "
               "sentences, not the steps themselves. Do not touch the peak or the ending.")
    else:
        aim = ("The peak's position is acceptable, but the ending starts before the peak "
               "has finished, or the setup runs past %.0f%% of the story. Delete sentences "
               "from the SETUP - the situation, the claim and the stake, all of which sit "
               "in front of the peak." % ARC_HOOK_MAX_PCT)

    anchor_line = (", ".join(sorted(anchors)) if anchors
                   else "any number, date, price or name")
    retry = ""
    if prior:
        retry = ("\nTHE PREVIOUS LIST WAS REFUSED, for this reason: %s\n"
                 "Fix that and send a new list.\n" % prior)

    system = ("You are a line editor for a first-person spoken story. You do NOT rewrite "
              "it and you do NOT write any new prose. You choose whole sentences to DELETE "
              "so that the story's peak lands where the shape requires it. Every sentence "
              "you name is searched for in the story exactly as you quote it, so copy it "
              "character for character with its punctuation; a sentence that cannot be "
              "found is reported as not found. The story is given to you with every "
              "sentence numbered, and a number cannot be mis-copied: name sentences by "
              "their number. If you quote the text instead, quote the WHOLE sentence, "
              "because a fragment that also sits inside another sentence cannot be aimed "
              "and is refused.\n"
              "Never name a sentence containing any of these, because they are the facts "
              "the story turns on: " + anchor_line + ".")
    user = (
        "MEASURED SHAPE OF THE STORY. Each figure is the share of its words that comes "
        "before that line ends, and the story is %d words.\n"
        "- the setup ends at %s (it must end by %.0f%%)\n"
        "- the story's peak sits at %s and must land between %.0f%% and %.0f%% - aim for "
        "about %.0f%%\n"
        "- the public powerlessness beat, the story's low point, sits at %s\n"
        "- the ending starts at %s\n\n"
        "THE STORY, one sentence per line, numbered. These lines ARE the story: name "
        "sentences from them and from nowhere else, and do not reword anything.\n"
        "%s\n\n"
        "WHAT TO DO\n%s\n\n"
        "THE ARITHMETIC\n"
        "- after your deletions the story must still be between %d and %d words\n"
        "- the peak should end up near word %d of the shortened story\n"
        "- the story must still end on its last line as it ends now, so never name that sentence\n"
        "%s"
        "- delete at least one sentence, and as few as will do the job%s\n\n"
        "Reply with ONE JSON object, no prose and no markdown fence:\n"
        '{"delete": [7, 12], "why": "one line on what these removals do to the shape"}\n'
        "Name each sentence by its NUMBER. A number cannot be mis-copied. You may quote "
        "the sentence instead if you prefer, but the quote must match the story exactly."
        % (words, pc(hook), ARC_HOOK_MAX_PCT, pc(peak),
           ARC_CLIMAX_MIN_PCT, ARC_CLIMAX_MAX_PCT, aim_pct, pc(low_beat), pc(landing),
           numbered, aim, min_words, max_words,
           round(aim_pct / 100.0 * words), turn_line, retry))
    return system, user


def arc_cut_apply(text: str, cuts) -> tuple[str, list, list, list]:
    """Delete the named sentences. Returns (text, removed, missing, ambiguous).

    Matching is on the normalised form of the sentence, so a quote with different spacing
    or a curly apostrophe still lands, and a quote that is not in the draft is reported
    rather than silently ignored. A sentence may also be named by its NUMBER - which is
    what the prompt asks for, since the model refused to quote at all until the story was
    put in front of it - and a quote that arrives with its number attached still lands.

    AMBIGUITY IS REPORTED, NOT GUESSED AT. The first version deleted every sentence that
    contained a quote, which is only safe while a quote is unique. Measured over 1,114
    sentences of real drafts, 0.27% are contained inside another sentence whose text
    differs: the villain's "I did it." sits inside "I did it, and it worked.", so one
    named admission would have deleted two sentences and one of them was the admission
    the plot turns on. A quote that lands in two DIFFERENT sentences cannot say which to
    cut, so neither is cut and the quote comes back as ambiguous - the retry then asks for
    a longer quote. Byte-identical duplicates are not ambiguous: removing either leaves
    the same text, so both go and the cut is still exact.
    """
    sentences = split_sentences(text or "")
    nums, wanted = [], []
    for c in (cuts or []):
        raw = str(c).strip()
        if not raw:
            continue
        if raw.isdigit():
            nums.append(int(raw))
            continue
        wanted.append(_norm_quote(re.sub(r"^\d+[.)]\s*", "", raw)))
    if not wanted and not nums:
        return text, [], [], []
    drop, missing, ambiguous = set(), [], []
    for n in nums:
        if 1 <= n <= len(sentences):
            drop.add(n - 1)
        else:
            missing.append(str(n))
    for w in wanted:
        exact = [i for i, s in enumerate(sentences) if _norm_quote(s) == w]
        hits = exact or [i for i, s in enumerate(sentences) if w and w in _norm_quote(s)]
        if not hits:
            missing.append(w)
        elif len({sentences[i] for i in hits}) > 1:
            ambiguous.append(w)
        else:
            drop.update(hits)
    keep = [s for i, s in enumerate(sentences) if i not in drop]
    removed = [s for i, s in enumerate(sentences) if i in drop]
    return " ".join(keep).strip(), removed, missing, ambiguous


def arc_repair_prompts(origin: str, arc: dict, low_beat: float | None = None,
                       anchors: set | None = None,
                       prior: str = "") -> tuple[str, str]:
    """Tell the writer where the shape is wrong, in words it can act on.

    Two faults in the first version were found by running it, not by reading it:

    1. INVERTED DIRECTION. For a peak that is too EARLY it said to compress what comes
       BEFORE the peak - which moves the peak even earlier, because the share is
       words-before-the-peak over the whole story. Run against the real draft it did
       exactly that: 45.9% became 36.3%.
    2. NO ARITHMETIC AND NO ANCHORS. "Must land between 60% and 85%" is not something a
       writer can aim at, and that same rewrite dropped $120, $45,000, 2023 and 2024
       while it over-compressed. The prompt now states word targets and names the
       anchors that have to survive.
    """
    words = len((origin or "").split())
    pos = (arc or {}).get("positions") or {}
    hook, peak, landing = pos.get("hook_end"), pos.get("climax"), pos.get("landing")
    aim_pct = (ARC_CLIMAX_MIN_PCT + ARC_CLIMAX_MAX_PCT) / 2.0
    setup_cap_word = round(ARC_HOOK_MAX_PCT / 100.0 * words)
    aim_word = round(aim_pct / 100.0 * words)
    min_word = round(ARC_CLIMAX_MIN_PCT / 100.0 * words)
    peak_word = None if peak is None else round(peak / 100.0 * words)
    after_words = None if peak_word is None else words - peak_word
    min_words, max_words = round(0.70 * words), round(1.30 * words)

    def pc(value) -> str:
        return "unmeasured" if value is None else "%.1f%%" % value

    if peak is not None and peak < ARC_CLIMAX_MIN_PCT:
        move = (
            "The peak is TOO EARLY, and the cause is what comes AFTER it: the story runs "
            "for %s more words once the story has turned, so the reversal lands early and "
            "the payoff after it runs long, usually by repeating itself.\n"
            "- Cut the AFTERMATH. Tell what happens between the peak and the ending in "
            "fewer sentences: drop anything that re-explains the outcome, restates the "
            "injustice, or reports one more reaction to it.\n"
            "- Do NOT shorten what comes BEFORE the peak, and do not reorder it. The "
            "peak's own events stay exactly where they are.\n"
            "- The peak's share rises because the story after it gets shorter.\n"
            "- CUT WHOLE SENTENCES. Never reword a sentence that carries a number, a "
            "date, a price or a name: keep those sentences exactly as they are, and "
            "delete or merge the ones around them. Rewording them is how the anchors "
            "below disappear."
            % ("about %d" % after_words if after_words is not None else "many"))
    elif peak is not None and peak > ARC_CLIMAX_MAX_PCT:
        move = (
            "The peak is TOO LATE, so the ending is crowded and the climb is doing too "
            "much work.\n"
            "- Compress the escalation that runs IN FRONT of the peak: tell each step "
            "that leads to it in fewer sentences, and cut any build-up that repeats an "
            "earlier step.\n"
            "- Do not delete a step of the ladder; shorten the way it is told.\n"
            "- Do not touch the ending.")
    else:
        move = (
            "The peak sits acceptably, but the shape around it is wrong: the setup runs "
            "past %.0f%% of the story, or the landing starts before the peak ends.\n"
            "- Compress the SETUP: the situation, the claim and what was at stake all "
            "sit in front of the peak, and it must be finished by word %d.\n"
            "- Keep the peak's events and keep the ending after it."
            % (ARC_HOOK_MAX_PCT, setup_cap_word))

    anchor_line = (", ".join(sorted(anchors)) if anchors
                   else "every number, date, price and name already in the draft")
    retry = ""
    if prior:
        retry = ("\nTHE PREVIOUS ATTEMPT WAS REFUSED, for this reason: %s\n"
                 "Fix that reason first. Every anchor below must appear in the rewrite, "
                 "and the length limits still apply.\n" % prior)

    system = ("You rewrite one first-person spoken story so its PEAK lands where the "
              "story's shape requires it, and you change nothing else. You keep every "
              "character, event, number, date, price and quoted line. You never invent an "
              "event, and you never move a landmark by ADDING story: the shape changes "
              "because the story around the peak gets tighter.\n\n" + SENTENCE_LAW)
    user = (
        "MEASURED SHAPE OF THE DRAFT. Each figure is the share of the story's words that "
        "comes before that line ends, and the draft is %d words.\n"
        "- the setup ends at %s (it must end by %.0f%%)\n"
        "- the turn where the evidence lands, which is the story's peak, sits at %s and "
        "must land between %.0f%% and %.0f%% - aim for about %.0f%%\n"
        "- the public powerlessness beat, the story's low point, sits at %s\n"
        "- the landing starts at %s\n\n"
        "THE SAME THING IN WORDS, because percentages are hard to aim at:\n"
        "- the rewrite must be between %d and %d words, counted, and should sit close "
        "to %d. The story is NOT being summarised: it is the same story with tighter "
        "telling, so most of it stays.\n"
        "- the setup must be finished by word %d\n"
        "- the peak should land near word %d, and never before word %d\n\n"
        "WHAT TO CHANGE\n%s\n\n"
        "ANCHORS THAT MUST STILL BE IN YOUR REWRITE, written exactly as they are now: "
        "%s\n"
        "The story must still end on its last line, exactly as it ends there now.%s\n\n"
        "RULES\n"
        "- Keep every existing fact, name, number, date, price and quoted line exactly as "
        "written.\n"
        "- Keep the order of events, and change nothing that happened.\n"
        "- Keep the ending word for word: the last line stays the last line, however it "
        "ends.\n"
        "- The rewrite must land between %d and %d words. Anything shorter has cut "
        "story the audience needs.\n"
        "- Write the full rewritten story first, as plain prose, as it is spoken.\n"
        "- Then, after the story, on its own line, write %s and then ONE JSON object "
        "holding the four quotes OF YOUR REWRITE, exactly as written, so each one can be "
        "searched for in the text above it:\n%s"
        % (words, pc(hook), ARC_HOOK_MAX_PCT, pc(peak),
           ARC_CLIMAX_MIN_PCT, ARC_CLIMAX_MAX_PCT, aim_pct, pc(low_beat), pc(landing),
           min_words, max_words, words, setup_cap_word, aim_word, min_word,
           move, anchor_line, retry,
           min_words, max_words,
           ARC_REPLY_MARKER,
           '{"setup_end": "quote", "public_beat": "quote", "turn": "quote", '
           '"landing": "quote"}'))
    return system, user


def arc_verdict(story: str, rquotes: dict, wanted: set, before_words: int,
                used_questions: list | None = None,
                arch: dict | None = None) -> tuple[str, dict, float | None]:
    """Why a rewrite cannot be adopted - or "" when it can.

    Deliberately pure: these are the rules that have to be provable, and none of them
    needs a model. Every fault returns its own sentence, because the sentence is what the
    retry is told and what the run report keeps.
    """
    if not story:
        return "empty rewrite", {}, None
    after_arc = arc_report(story, _arc_map(rquotes))
    after_low, _how = locate_quote_in(story, rquotes.get("public_beat", ""))
    lost = sorted(wanted - protected_tokens(story))
    ratio = len(story.split()) / max(1, before_words)
    closing = closing_question_stats(story)
    worn = _norm_question(closing.get("question")) in {
        _norm_question(q) for q in (used_questions or [])}
    if not 0.70 <= ratio <= 1.30:
        # Judged before the anchors: a reply that is not the story will be missing all of
        # them, so "changed length by -91%" is the true diagnosis for a 44-character
        # reply while "dropped ['$120', '$45,000']" is only a symptom of it.
        reason = "rewrite changed length by %+.0f%%" % ((ratio - 1) * 100)
    elif lost:
        reason = "rewrite dropped %s" % (lost[:6],)
    elif not after_arc["verified"]:
        reason = ("its turning points could not be located (%s)"
                  % (after_arc["match"].get("climax") or "no quote"))
    elif closes_on_statement(arch) and closing.get("has_question"):
        # A shape that lands flat: the rewrite must NOT ask a question, and it cannot
        # have lost one it never asked. Without this, every rewrite a statement shape can
        # produce is refused as "the rewrite lost the closing question" and the pass
        # spends both of its attempts doing it.
        reason = "the rewrite ends on a question, and this shape lands on a statement"
    elif not closes_on_statement(arch) and not closing.get("has_question"):
        reason = "the rewrite lost the closing question"
    elif not closes_on_statement(arch) and worn:
        reason = "the rewrite landed on a question an earlier story already used"
    elif not arc_accept_ok(after_arc):
        reason = "its shape is still wrong (%s)" % arc_brief(after_arc, after_low)
    else:
        reason = ""
    return reason, after_arc, after_low


def arc_pass(gen, text: str, verbose: bool = True,
             used_questions: list | None = None,
             quotes: dict | None = None,
             on_attempt=None,
             attempts: tuple = ARC_REPAIR_ATTEMPTS,
             prior: str = "",
             arch: dict | None = None) -> tuple[str, dict]:
    """Put the story's peak inside its band, or keep the draft and say why not.

    One small locator call per family, and a rewrite bought only when the measured peak
    is out of band. The rewrite is adopted only when its OWN quotes locate and measure
    inside the band, every anchored fact survives, the closing question survives, and
    the length did not swing. Anything else costs one call and changes nothing.

    Nothing here blocks a family: a locator that fails, or that returns a peak which
    cannot be found in the draft, is recorded as UNVERIFIED and the draft is kept. An
    unmeasured arc must never be silently reported as a good one, and it must never be
    reported as a bad one either.

    `quotes` lets a caller that already located this draft hand the result back in, so
    the rewrite half can be run on its own - the two halves can otherwise be split by a
    daily token cap, and re-locating to retry a rewrite spends the pool twice. `on_attempt`
    is called with `info` after EVERY attempt, so a caller that can be killed mid-stage
    (a spent daily pool between attempt 1 and its retry) can write down what each attempt
    actually produced instead of losing it to the process.
    """
    original = text
    before_words = len((text or "").split())
    info: dict = {"applied": False, "before_words": before_words,
                  "after_words": before_words, "locate_calls": 0, "repair_calls": 0}
    if not (text or "").strip() or before_words < 60:
        info["reason"] = "too short to have an arc"
        return text, info

    if quotes is None:
        info["locate_calls"] = 1
        try:
            sys_p, usr_p = arc_locator_prompts(text)
            quotes = gen.chat_json(sys_p, usr_p, max_tokens=ARC_LOCATOR_MAX_TOKENS,
                                   tag="arc:locate")
        except Exception as exc:
            info["reason"] = "the locator call failed (%s)" % type(exc).__name__
            return text, info
    if not isinstance(quotes, dict) or not str(quotes.get("turn") or "").strip():
        info["reason"] = "the locator named no peak"
        return text, info

    arc = arc_report(text, _arc_map(quotes))
    # The peak IS the turn, so its position is the one arc_report just measured. What is
    # located separately is the humiliation beat - the story's low point - reported beside
    # the peak so the shape can be read whole. Nothing is banded on it.
    humiliation, _how = locate_quote_in(text, quotes.get("public_beat", ""))
    info["locate"] = {"arc": arc, "turn_pct": arc["positions"].get("climax"),
                      "humiliation_pct": humiliation,
                      "quotes": {k: quotes.get(k, "") for k in ARC_QUOTE_KEYS}}
    if not arc["verified"]:
        info["reason"] = ("the turning points could not be located in the draft (%s)"
                          % (arc["match"].get("climax") or "no quote"))
        return text, info
    info["reason"] = "peak already in band (%s)" % arc_brief(arc, humiliation)
    if arc_shape_ok(arc):
        return text, info

    wanted = protected_tokens(text)
    after_arc: dict = {}
    after_turn: float | None = None
    # TWO attempts at most, and the second one is told why the first was refused. An
    # out-of-band family therefore costs one extra call, and a family whose peak is
    # already in band costs none - the same shape the rhythm pass uses.
    for attempt in attempts:
        info["repair_calls"] = attempt
        # Cleared per attempt: the cut branch records its fault here, and a stale one
        # would be read back as the NEXT attempt's verdict.
        info.pop("reason", None)
        # Attempt 1 names sentences to delete; attempt 2 rewrites the story. The cut is
        # cheap and cannot reword a fact; the rewrite can restructure and is the stronger
        # tool when cutting cannot reach the band.
        strategy = "cut" if attempt == 1 else "rewrite"
        info["strategy"] = strategy
        try:
            if strategy == "cut":
                csys, cusr = arc_cut_prompts(text, arc, humiliation, wanted, prior,
                                             low_quote=(quotes or {}).get("public_beat", ""))
                reply = gen.chat_json(csys, cusr, max_tokens=ARC_CUT_MAX_TOKENS,
                                      tag="arc:cut")
                cuts = reply.get("delete") if isinstance(reply, dict) else None
                if not isinstance(cuts, list) or not cuts:
                    candidate, rquotes = "", {}
                    info["reason"] = "the reply named no sentences to delete"
                else:
                    candidate, removed, missing, ambiguous = arc_cut_apply(text, cuts)
                    rquotes = quotes
                    info["removed"] = len(removed)
                    info["removed_sentences"] = removed[:12]
                    if missing:
                        info["reason"] = ("the reply named %d sentence(s) that are not in "
                                          "the draft" % len(missing))
                        candidate = ""
                    elif ambiguous:
                        info["ambiguous"] = len(ambiguous)
                        info["reason"] = ("the reply quoted %d fragment(s) that sit inside "
                                          "more than one sentence, so the cut cannot be "
                                          "aimed" % len(ambiguous))
                        candidate = ""
            else:
                rsys, rusr = arc_repair_prompts(text, arc, humiliation, wanted, prior)
                reply = gen.chat(rsys, rusr, max_tokens=ARC_REPAIR_MAX_TOKENS,
                                 tag="arc:repair")
                if isinstance(reply, dict):  # a stub, or a parsed object handed back
                    candidate = str(reply.get("story") or "").strip()
                    rquotes = reply.get("arc") if isinstance(reply.get("arc"), dict) else {}
                else:
                    candidate, rquotes = split_arc_reply(reply)
        except Exception as exc:
            info["reason"] = "the arc repair call failed (%s)" % type(exc).__name__
            return text, info
        info["repair_chars"] = len(reply or "")
        # Kept for EVERY attempt. "The model returned nothing" and "the model returned
        # something this code could not read" are different faults, and a 44-character
        # reply can only be told apart from an empty one by looking at it.
        if isinstance(reply, str):
            info["raw_reply"] = reply[:600]
        if info.get("reason"):
            reason, after_arc, after_low = info["reason"], {}, None
        else:
            reason, after_arc, after_low = arc_verdict(candidate, rquotes, wanted,
                                                      before_words, used_questions, arch)
        if not reason:
            candidate, splits = split_long_sentences(candidate)
            info.update({"applied": True, "after_words": len(candidate.split()),
                         "after": {"arc": after_arc, "humiliation_pct": after_low},
                         "split_count": splits, "reason": "peak moved into band",
                         "attempts": attempt})
            if verbose:
                print("      \U0001f3af origin arc %s accepted: %s"
                      % (strategy, arc_brief(after_arc, after_low)))
            if on_attempt:
                on_attempt(info)
            return candidate, info
        info["rejected"] = {"reason": reason, "arc": after_arc,
                            "humiliation_pct": after_low, "attempt": attempt,
                            "strategy": strategy}
        # EVERY attempt's fault is kept. Reporting only the last one hid the useful
        # diagnostic: a cut refused for naming a sentence that is not in the draft came
        # back as "empty rewrite", which says nothing about what to fix.
        info.setdefault("attempt_reasons", []).append(
            {"strategy": strategy, "reason": reason})
        prior = reason
        if verbose:
            print("      \u21bb origin arc %s refused (%s)%s"
                  % (strategy, reason, " - retrying with the reason"
                     if attempt != attempts[-1] else " - keeping the draft"))
        if on_attempt:
            on_attempt(info)
    _tried = info.get("attempt_reasons") or [{"strategy": "repair", "reason": prior}]
    _detail = "; ".join("%s: %s" % (r["strategy"], r["reason"]) for r in _tried)
    info["reason"] = ("the arc repair was refused %s (%s) - keeping the draft"
                      % ("twice" if len(attempts) > 1 else "once", _detail))
    return original, info


def arc_report(origin: str, arc: dict | None) -> dict:
    """Measure the arc from the critic's quotes instead of trusting its summary."""
    sentences = split_sentences(origin)
    counts = [len(s.split()) for s in sentences]
    total = sum(counts)
    cum, run = [], 0
    for c in counts:
        run += c
        cum.append(run)
    out = {
        "sentences": len(sentences), "words": total,
        "climax_window_pct": [ARC_CLIMAX_MIN_PCT, ARC_CLIMAX_MAX_PCT],
        "positions": {}, "match": {},
        # WHAT WAS MEASURED FROM, kept with the measurement. Only the positions used to
        # be stored, so a family could not be re-measured or re-cut without paying for
        # another call: of the families on disk, one in ten stored a quote at all. The
        # stored dict is the exact input arc_report() takes, so replaying is one line.
        "quotes": {str(k): str(v or "") for k, v in (arc or {}).items()
                   if str(k).endswith("_quote")},
    }
    for key in ("hook_end", "climax", "landing"):
        pct, how = _locate_quote((arc or {}).get(key + "_quote", ""), sentences, cum, total)
        out["positions"][key] = None if pct is None else round(pct, 1)
        out["match"][key] = how
    c = out["positions"]["climax"]
    out["verified"] = c is not None
    out["climax_in_band"] = None if c is None else (
        ARC_CLIMAX_MIN_PCT <= c <= ARC_CLIMAX_MAX_PCT)
    h, l = out["positions"]["hook_end"], out["positions"]["landing"]
    out["hook_early"] = None if h is None else h <= ARC_HOOK_MAX_PCT
    # No claim about the landing unless it was actually located: an unlocatable quote
    # must not be reported as "the landing starts before the climax".
    out["landing_after_climax"] = None if (c is None or l is None) else (l > c)
    notes = []
    if c is None:
        notes.append("the climax could not be located in the draft (%s)" % out["match"]["climax"])
    elif not out["climax_in_band"]:
        notes.append("the climax lands at %.0f%% of the story, outside the %d-%d%% window"
                     % (c, ARC_CLIMAX_MIN_PCT, ARC_CLIMAX_MAX_PCT))
    if out["landing_after_climax"] is False:
        notes.append("the landing starts before the climax")
    if out["hook_early"] is False:
        notes.append("the setup runs past %.0f%% of the story" % ARC_HOOK_MAX_PCT)
    out["notes"] = notes
    return out


# ---------------------------------------------------------------------------
# rhythm pass
# ---------------------------------------------------------------------------
# The mined card gives this niche a median of 9 words per sentence, with most
# sentences between 3 and 20. Three consecutive families written to that
# instruction came out at 18.9 / 15.7 / 18.2, and the critic kept flagging it —
# so the target is enforced after generation instead of asked for in the prompt.
# Target: kill the long tail, not the median.
#
# The card's pooled median really is 9 words, and it is NOT an artefact of the
# punctuation-less runs it filters: recomputed over every sentence the corpus
# still medians 9.0. But per creator the medians run 5, 5, 7, 7, 9, 9, 9, 10, 10,
# 12, 12, 12.5, 14, 16, 18 — a wide spread, and the forge writes at the long end
# of it. Chasing a pooled 9 by rewriting an existing draft is not achievable: a
# median only moves if most sentences shrink, and neither an LLM rewrite (three
# families: 16->13.5, 15->15, 17->17) nor mechanical splitting (13.5->13) came
# close, because most long sentences have no clean clause joint and shortening
# them further would mean deleting content. What actually makes the narration drag
# is the long tail, and that IS fixable: mechanical splitting took over-20-word
# sentences from 20%/13%/32% down to 2%/7%/8% in the same drafts.
#
# So the band is stated in terms that can be enforced, and the median is reported
# for information rather than used as a pass/fail gate.
# THE REFERENCE SHAPE - measured, not chosen. 2,160 sentences across the 16 videos
# this channel is modelled on (vibe_media/_transcripts, 26,045 words):
#
#   median 8 | mean 12.1 | p25 5 | p75 14 | p90 20
#   38.4% under 7 words | 23.1% are 1-4 words | 10.0% run past 20
#
# Two things follow, and the old law got both wrong. First the typical sentence is
# EIGHT words, not eleven, and 38% of the reference is under seven - so short is the
# DEFAULT here, not an error to avoid. Second the shape ALTERNATES rather than being
# uniformly short: a quarter of the sentences are four words or fewer AND a tenth run
# past twenty. The old law forbade both ends, which flattened the prose into the
# uniform middle, and the forged corpus duly came out at median 10, under-7 25%,
# over-20 6.7% - fewer short sentences, fewer long ones, and a higher median than the
# material it was imitating.
REFERENCE_MEDIAN = 8            # half the sentences are 8 words or shorter
REFERENCE_PCT_UNDER_7 = 38      # about a third are under 7 words
REFERENCE_PCT_OVER_20 = 10      # a tenth run past 20: rare, not forbidden
REFERENCE_TYPICAL_FLOOR = 3     # most sentences sit between here and...
REFERENCE_TYPICAL_CEIL = 19     # ...here, which is what the card says too
REFERENCE_ABSURD = 28           # nothing measured in the material runs further
# The size of the sample those numbers came from. Quoted in the critic's brief, so
# it is a constant here and the selftest re-measures it against the transcripts.
REFERENCE_SENTENCES = 2160

RHYTHM_TARGET_MEDIAN = REFERENCE_MEDIAN   # the niche's pooled median, now enforced
RHYTHM_SOFT_MIN = 7           # the median floor: below this the draft reads staccato
RHYTHM_HARD_MAX = 20          # a sentence longer than this drags in narration
RHYTHM_ADAPTIVE_FLOOR = 10    # lowest split threshold the median walk will try
RHYTHM_TARGET_LONGEST = 25    # a sentence longer than this is a run-on
RHYTHM_MAX_PCT_OVER = 10.0    # keep over-20-word sentences under this share
# The median is a target, not a pass/fail line: one family can swing it two words. So
# the pass only buys a rewrite when the median is this far past the target, and a
# rewrite is only accepted when it moves the median toward it.
RHYTHM_MEDIAN_TOLERANCE = 3
RHYTHM_MEDIAN_CEILING = RHYTHM_TARGET_MEDIAN + RHYTHM_MEDIAN_TOLERANCE

# ---------------------------------------------------------------------------
# HOW LONG A STORY IS - stored in MINUTES, converted at the rate the audio is made at.
#
# This channel narrates at a MEASURED 251 words per minute (the cloned voice at 1.15x;
# forge_index.WPM reads the same number). Writing the contract in minutes and deriving
# the words from that rate is what stops the prompt, the guard and the rendered video
# from drifting apart.
#
#   any account      2:45 - 3:00   (690 - 753 words)   <- the hard contract
#   the narrator's    2:57 - 3:00   (740 - 753 words)   <- where it USUALLY lands
#
# THE THREE-MINUTE CONTRACT, AND THE WORDS ARE THE FULL THREE MINUTES. 3:00 is the
# published limit on this format and the short shelf is where the views are, so the
# ceiling is exactly 3:00 of words - 753 of them - and NOT a few seconds short of
# it. The written story is the whole three minutes; the finished narration lands
# slightly under the mark, because a text of 753 words does not read back at the
# nominal rate on every line. Writing to a 2:57 ceiling to make room for that would
# spend the headroom twice and ship a two-fifty-something video: the length people
# watch is the three minutes, so the three minutes is what gets written.
#
# The hard contract is a floor and a ceiling with different jobs:
#   floor   - below it the story is not complete, so length_guard() buys one attempt
#             to have the missing beats written;
#   ceiling - above it the video is no longer a short, and it will not render at the
#             format this channel posts.
# Between the two the length is whatever the story needs, and the completeness gate is
# the ARC, which is verified from the critic's own quoted turning points - not a count.
#
# The origin's 2:51 is a TARGET, deliberately not a floor: "usually 2:51" is not
# "always", and a floor there would buy a lengthening call for every lean-but-complete
# story, and padding is the one thing these stories cannot absorb. Spend the words on
# the middle of the ladder, never on a beat that is already told.
WORDS_PER_MINUTE = 251


def words_in_minutes(minutes: float) -> int:
    """What a length in minutes is worth in words at this channel's measured rate."""
    return int(round(minutes * WORDS_PER_MINUTE))


STORY_MIN_MINUTES = 2.75
STORY_MAX_MINUTES = 3.0
ORIGIN_TARGET_MIN_MINUTES = 2.95

STORY_MIN_WORDS = words_in_minutes(STORY_MIN_MINUTES)              # 690
STORY_MAX_WORDS = words_in_minutes(STORY_MAX_MINUTES)              # 753
ORIGIN_TARGET_MIN_WORDS = words_in_minutes(ORIGIN_TARGET_MIN_MINUTES)   # 740

# The origin keeps the STORY band as its hard contract, so nothing it did before stops
# being valid - only its stated target moved.
ORIGIN_MIN_WORDS = STORY_MIN_WORDS
ORIGIN_MAX_WORDS = STORY_MAX_WORDS

# Which account is held to which band, keyed by the checkpoint tag so a caller cannot
# pass a tag the guard does not know and silently get the wrong contract.
_POV_BAND = (STORY_MIN_WORDS, STORY_MAX_WORDS)
_WORD_BANDS = {
    "origin": (ORIGIN_MIN_WORDS, ORIGIN_MAX_WORDS),
    "villain": _POV_BAND,
    "villain_pov": _POV_BAND,
    "bystander": _POV_BAND,
    "bystander_pov": _POV_BAND,
}


def word_band(account: str) -> tuple:
    """The hard word contract for an account, from its checkpoint tag."""
    key = (account or "origin").split(":")[0].strip().lower()
    return _WORD_BANDS.get(key, (ORIGIN_MIN_WORDS, ORIGIN_MAX_WORDS))


def minutes_label(words: int) -> str:
    """A word count as running time, at the measured rate: 753 -> "3:00"."""
    secs = int(round(int(words) / float(WORDS_PER_MINUTE) * 60))
    return "%d:%02d" % (secs // 60, secs % 60)


def band_text(account: str = "origin") -> str:
    """The contract in the words the WRITER is handed: a running time and its words."""
    lo, hi = word_band(account)
    return ("%s-%s of narration (%s-%s words at this channel's measured %d wpm)"
            % (minutes_label(lo), minutes_label(hi), format(lo, ","),
               format(hi, ","), WORDS_PER_MINUTE))


def length_brief(a: dict, account: str = "origin") -> str:
    """One line for the run report: what the account measured, against its contract."""
    words = int(a.get("words") or 0)
    lo, hi = word_band(account)
    if not lo <= words <= hi:
        where = "OUT OF CONTRACT (%d-%d, %s-%s)" % (lo, hi, minutes_label(lo),
                                                    minutes_label(hi))
    elif account == "origin" and words < ORIGIN_TARGET_MIN_WORDS:
        where = ("in contract, under the usual %s target - no call spent"
                 % minutes_label(ORIGIN_TARGET_MIN_WORDS))
    else:
        where = "in contract"
    return "%d words ~%s of narration, %s" % (words, minutes_label(words), where)


def measure_length_contract(texts: dict, accounts=("origin",)) -> dict:
    """Every shipped account against the band it is held to, from its own text.

    The guard is per-account and best-effort; this is the verdict. `missed` is what
    the run report prints and what the publishable gate reads.
    """
    out: dict = {"accounts": {}, "ok": True, "missed": []}
    for acct in accounts:
        body = (texts.get(acct) or "").strip()
        if not body:
            continue
        words = len(body.split())
        lo, hi = word_band(acct)
        out["accounts"][acct] = {"words": words, "band": [lo, hi],
                                 "short_by": max(0, lo - words),
                                 "over_by": max(0, words - hi),
                                 "ok": lo <= words <= hi}
    out["missed"] = [a for a, v in out["accounts"].items() if not v["ok"]]
    out["ok"] = not out["missed"]
    return out

# THIS TEXT NOW BELONGS TO THE REPAIR PASS, NOT THE WRITER.
#
# It started as a generation-time law, on the reasoning that a finished draft cannot
# be rewritten into the niche's rhythm: three families written under the old vague
# line ("short, punchy sentences") came out at 18.9 / 15.7 / 18.2 words per sentence,
# and neither an LLM rewrite (16->13.5, 15->15, 17->17) nor mechanical splitting
# (13.5->13) pulled a median down afterwards, because a median only moves if MOST
# sentences shrink and most long sentences have no safe clause joint.
#
# It has been moved back to a post-generation pass deliberately. The writer now tells
# the story freely and this is the brief the repair pass works from. The honest
# expectation that comes with the move: the RUN-ON TAIL is fixable here, because
# splitting is mechanical and loses nothing, while the MEDIAN is reported rather than
# guaranteed, because moving it means cutting facts.
SENTENCE_LAW = f"""SENTENCE LENGTH - a hard rule, and these numbers are MEASURED, not \
taste. They come from the videos this channel is modelled on: 2,160 sentences whose \
median is {REFERENCE_MEDIAN} words.
- HALF YOUR SENTENCES ARE {REFERENCE_MEDIAN} WORDS OR FEWER. Aim the typical sentence at \
{REFERENCE_MEDIAN}. Most sit between {REFERENCE_TYPICAL_FLOOR} and {REFERENCE_TYPICAL_CEIL} words.
- SHORT IS THE DEFAULT, NOT A MISTAKE. {REFERENCE_PCT_UNDER_7}% of the reference sentences are \
under seven words, and almost a quarter are four words or fewer. "I froze." / "He \
left." / "Then nothing." are the sound of this niche, and a run of them is normal.
- ALTERNATE. The opposite failure - and the one to avoid above all - is a draft of \
uniformly medium sentences. After a longer one, land a short one. Vary the length or \
none of this works.
- ONE CLAUSE PER SENTENCE. Never join two ideas with a comma, or with "and", "but", \
"so", "because", "while" or "which". End the sentence and start a new one.
- A LONG SENTENCE IS RARE, NOT FORBIDDEN. About one in ten of the reference sentences \
runs past {RHYTHM_HARD_MAX} words, so a long one is allowed where the moment needs it. But \
the typical sentence stays at {REFERENCE_MEDIAN}, and nothing runs past {REFERENCE_ABSURD}.
- If a sentence is still going after fourteen words, look for its clause joint and \
start a new sentence there.
- Wrong: "I had given that company eleven years, and when the new manager arrived he \
decided my department was overhead, so he cut it."
  Right: "Eleven years. The new manager arrived in March with a list of cuts. My \
department was on it. Six weeks later, so was I."
- Facts still come first: when a fact is long, give it its own short sentence instead \
of trimming the fact."""

# --- FLOW: the momentum rule -------------------------------------------------
# Measured on the same 32 kbps transcription ruler, reference vs this channel's
# own latest upload:
#
#   reference (@redlore0, 6:55): 298 wpm, longest pause 0.28s, 0 pauses >1s,
#                                median 4 words/sentence, 2,064 words
#   this channel   (1:32)      : 251 wpm, longest pause 0.50s, 0 pauses >1s,
#                                median 14 words/sentence, 385 words
#
# So the reference's "never stops talking" feel is NOT speed (16% apart) and NOT
# absence of silence (neither has a real dead-air gap). Two other things make it:
# sentences are chained with almost no connective tissue, and nothing in the
# script ever idles. We take the second half of that deliberately and skip the
# first - a 4-word median reads rushed, which is the opposite of the ask. What is
# enforced here is only that every sentence carries a new beat.
FLOW = """MOMENTUM - the story never idles. In the reference videos for this niche the
narrator never stops to react, summarise or set a scene, because there is no room for it
between beats.
- EVERY sentence must add something the viewer does not already have: a fact, a number,
  an action, or a spoken line. A sentence that only reports a feeling, only describes a
  room, or only restates what came before gets deleted.
- No reaction-only sentences. Attach the reaction to the action: "I read the email
  twice" beats "I was stunned".
- No recaps, in any wording. Never re-tell the viewer something they already have.
- No connective filler: "so anyway", "meanwhile", "at that point", "as you can
  imagine". Step straight from one beat to the next.
- One breath is allowed at a scene change, and one at the climax. Nowhere else."""



def sentence_lengths(text: str) -> list[int]:
    parts = split_sentences(text)
    return [len(s.split()) for s in parts]


def rhythm_stats(text: str) -> dict:
    lens = sentence_lengths(text)
    if not lens:
        return {"sentences": 0, "median": 0.0, "pct_over_hard": 0.0, "longest": 0,
                "words": len((text or "").split())}
    over = sum(1 for n in lens if n > RHYTHM_HARD_MAX)
    return {
        "sentences": len(lens),
        "median": round(statistics.median(lens), 1),
        "pct_over_hard": round(over / len(lens) * 100, 1),
        "longest": max(lens),
        "words": len((text or "").split()),
    }


_NUMBER_RE = re.compile(r"\$\d[\d,]*|\b\d{1,4}(?::\d\d)?\s?(?:am|pm)?\b|#\d+", re.I)
_PROPER_RE = re.compile(r"\b[A-Z][a-z]{2,}\b")

# Words that are capitalised only because they OPEN a sentence. Without this list the
# "recurring capital is a name" rule below promotes them to protected facts, and a
# rewrite that legitimately rephrases a sentence opening gets rejected for "dropping"
# the word "and". Sentence-initial capitals were already excluded once; this completes
# that fix for words that recur at the start of several sentences.
_NOT_A_NAME = set("""a an the and but or nor so yet for if when while because although
then than that this these those there here what where who whom whose why how whether
he she it they we you i his her its their our your my me him them us one
was were is are am be been being do does did doing have has had having
will would can could shall should may might must
not no none nothing nobody somebody someone anybody anyone everybody everyone
every each both all some any few many much more most other another such same own
just only also even still ever never once again already almost always often
after before during until since about above below over under further
everywhere anywhere somewhere nowhere nowadays sometimes
yes yeah okay ok well now then instead anyway suddenly finally later
""".split())


def protected_tokens(text: str) -> set[str]:
    """Facts a rewrite must not lose: numbers, prices, times, and names.

    Names and figures are what make these stories credible, and a "shorten the
    sentences" instruction is exactly the kind of edit that quietly drops them.

    A capitalised word is only treated as a NAME when it is capitalised inside a
    sentence. Sentence-initial capitals are just capitalisation ("When", "The",
    "Somebody"), and counting them rejected a perfectly good rewrite that merely
    began its sentences differently. A name that appears more than once is
    protected wherever it appears.

    Mid-sentence capitals are filtered through _NOT_A_NAME as well, which the recurring
    branch already did. A capitalised "Can" after a colon or a "Did" opening a quoted line
    is dialogue, not a fact - measured on the 38 drafts in forge_samples, the unfiltered
    branch was protecting 52 ordinary words ("you" in twenty drafts), and F1's remorse
    rewrite was thrown away for dropping "did".
    """
    t = text or ""
    protected = {m.group(0).strip().lower() for m in _NUMBER_RE.finditer(t)}
    counts: dict[str, int] = {}
    for sentence in split_sentences(t):
        toks = sentence.split()
        for i, tok in enumerate(toks):
            m = re.match(r"[A-Z][a-z]{2,}", tok.strip("“”\"'(),.!?;:"))
            if not m:
                continue
            word = m.group(0).lower()
            counts[word] = counts.get(word, 0) + 1
            if i > 0 and word not in _NOT_A_NAME:
                protected.add(word)
    # recurring capitalised words are names even when they open a sentence
    protected |= {w for w, n in counts.items() if n > 1 and w not in _NOT_A_NAME}
    return protected


def rhythm_prompts(text: str) -> tuple[str, str]:
    system = ("You are a line editor for a spoken narration. You shorten sentences "
              "and change nothing else. You never add, remove, reorder or invent any "
              "fact, name, number, date, price, or line of dialogue, and you never add "
              "commentary or comparisons. The ONE exception is the closing question: "
              "if the text ends on one, keep it exactly as written. Never delete it - "
              "it is the last line of these accounts, not an addition.")
    user = (f"Rewrite the text below so its sentences match this rhythm: median "
            f"{RHYTHM_TARGET_MEDIAN} words per sentence, and no sentence longer than "
            f"{RHYTHM_HARD_MAX} words.\n\n"
            "RULES\n"
            "- Split long sentences at their natural joint (a comma, or a word like "
            "'and', 'but', 'so', 'because', 'while', 'which') into two or three "
            "shorter sentences.\n"
            "- Keep EVERY fact, name, number, date, price and quoted line exactly as "
            "written. Do not reorder events. Do not add information. Do not delete "
            "information.\n"
            "- Do not add rhetorical questions, comparisons, or commentary.\n"
            "- Keep paragraph breaks where they are.\n"
            "- Return the full rewritten text only: no preamble, no headings, no notes.\n\n"
            f"TEXT:\n{text}")
    return system, user


# Split points that leave both halves as real sentences.
#
# Only four conjunctions qualify. Each must be followed by its OWN subject, or the
# split produces a fragment: an earlier version cut at ", and" blindly and emitted
# "...on the coffee table, and. Said, \"Mom...\"". Relative clauses ("which") are
# excluded outright because "Which he then moved." cannot stand alone.
SPLIT_JOIN_RE = re.compile(
    r"(?:,\s+|\s+)(and|but|so|then)\s+|;\s+", re.I)
# Case-paired on purpose. This was written as lowercase pronouns with no case flag,
# so it never matched a capital "I" - and in a first-person account "..., and I ..."
# is the most common joint there is. Measured on a real origin: the run-on pass made
# 0 splits and the median stayed at 12; with the pronouns case-paired it makes 3 and
# the median reaches the ceiling. A blanket re.I is not the fix - it would also make
# the [A-Z][a-z]+ branch match any word, so ', and telling me to stop' would emit the
# fragment 'Telling me to stop.' That branch stays case-sensitive.
SUBJECT_START_RE = re.compile(
    r"^(?:[Ii]|[Ii]'m|[Ii]'d|[Ii]'ve|[Hh]e|[Hh]e's|[Ss]he|[Ss]he's|[Tt]hey|[Tt]hey're|"
    r"[Ww]e|[Ww]e're|[Ii]t|[Ii]t's|[Yy]ou|[Tt]he|[Mm]y|[Hh]is|[Hh]er|[Tt]heir|[Oo]ur|"
    r"[Tt]his|[Tt]hat|[Tt]here|[Ee]veryone|[Nn]obody|[Nn]o one|[Ss]omeone|"
    r"the\s|[A-Z][a-z]+)\b")


def _split_once(sentence: str, hard_max: int = RHYTHM_HARD_MAX) -> tuple[str, str] | None:
    """Best safe clause joint in this sentence, or None if there is none."""
    best = None
    for m in SPLIT_JOIN_RE.finditer(sentence):
        left = sentence[:m.start()].strip(" ,;")
        right = sentence[m.start():].strip()
        right = right.lstrip(";, ").strip()
        if right[:1].islower() and (m.group(1) or "").lower() in ("and", "but", "so", "then"):
            pass  # keep the conjunction, it opens the new sentence
        elif (m.group(1) or "") == "":
            pass  # semicolon split, right starts the new sentence as-is
        else:
            continue
        after_conj = right
        conj = (m.group(1) or "").lower()
        if conj:
            after_conj = right[len(conj):].strip()
            if not SUBJECT_START_RE.match(after_conj):
                continue          # no subject after the conjunction -> fragment
        if len(left.split()) < 4 or len(after_conj.split()) < 4:
            continue
        if len(after_conj.split()) > hard_max * 2:   # do not create a new monster
            continue
        balance = abs(len(left.split()) - len(after_conj.split()))
        if best is None or balance < best[0]:
            best = (balance, left, right)
    if best is None:
        return None
    return best[1], best[2]


def split_long_sentences(text: str, hard_max: int = RHYTHM_HARD_MAX) -> tuple[str, int]:
    """Break run-on sentences at their clause joints. No model, no quota.

    Nothing is deleted or reordered: the same words come out in the same order, so
    facts cannot be lost. That is why this runs before any rewrite is considered.
    """
    fixed = 0
    out_paras = []
    for para in (text or "").split("\n\n"):
        sentences = split_sentences(para)
        done: list[str] = []
        for sentence in sentences:
            queue = [sentence]
            guard = 0
            while queue and guard < 60:
                guard += 1
                cur = queue.pop(0)
                if len(cur.split()) <= hard_max:
                    done.append(cur)
                    continue
                halves = _split_once(cur, hard_max)
                if not halves:
                    done.append(cur)
                    continue
                left, right = halves
                right = right[0].upper() + right[1:] if right else right
                fixed += 1
                queue = [f"{left}.", right] + queue
            done.extend(queue)
        out_paras.append(" ".join(done))
    return "\n\n".join(out_paras), fixed


def split_to_median(text: str) -> tuple[str, int]:
    """Split as far as the clause joints allow, then stop.

    split_long_sentences() only reaches RUN-ONS (sentences past RHYTHM_HARD_MAX), and
    a draft whose MEDIAN is over the ceiling is not a run-on problem: measured on a
    real origin, the median sat at 12 with its only safe joints in the 14-19 word
    band, so the run-on pass never touched them, the median never moved, and the model
    rewrite was asked for the impossible twice and rejected twice. So the threshold
    walks DOWN toward the median target, taking the least aggressive setting that
    reaches the ceiling, and stopping before the median reads staccato. The same words
    come out in the same order, so no fact can be lost. A no-op on a draft the run-on
    pass already fixed.
    """
    best, fixed = split_long_sentences(text)
    if rhythm_stats(best)["median"] <= RHYTHM_MEDIAN_CEILING:
        return best, fixed
    for hm in range(RHYTHM_HARD_MAX - 1, RHYTHM_ADAPTIVE_FLOOR - 1, -1):
        cand, n = split_long_sentences(text, hard_max=hm)
        median = rhythm_stats(cand)["median"]
        if median < RHYTHM_SOFT_MIN:
            break                # this threshold reads staccato - keep the last good one
        best, fixed = cand, n
        if median <= RHYTHM_MEDIAN_CEILING:
            break
    return best, fixed


def restore_landing(text: str, candidate: str, tag: str = "",
                    verbose: bool = True,
                    arch: dict | None = None) -> tuple[str, dict]:
    """Put back a closing question that an ACCEPTED rewrite dropped.

    The other half of salvage_landing(). A rewrite can lose the landing and still be
    accepted, because every accept path is judged on the body: repair_pass on
    violations reduced, rhythm_pass on the long tail shortened, length_guard on word
    count. None of them looks at the closing question, so on the two accounts where
    it is mandatory a rewrite could quietly delete it, be adopted for being otherwise
    good, and ship an account with no landing - the same failure the rejection case
    produces by a different route.

    The draft's own question is put back, not the rewrite's, and the body is left
    byte-identical, so this cannot touch a fact. Checked rather than assumed, like the
    guard it sits beside.
    """
    info: dict = {"restored": False, "question": ""}
    if not _question_tagged(tag, arch):
        info["reason"] = "this account does not have to land on a question"
        return candidate, info
    had = closing_question_stats(text)
    if not had["has_question"]:
        info["reason"] = "the draft had no landing to lose"
        return candidate, info
    if closing_question_stats(candidate)["has_question"]:
        info["reason"] = "the rewrite kept its landing"
        return candidate, info
    body = (candidate or "").rstrip()
    merged = body + "\n\n" + had["question"].strip()
    if (not merged.startswith(body)
            or not protected_tokens(candidate) <= protected_tokens(merged)):
        info["reason"] = "the restored page did not preserve the rewrite's facts"
        return candidate, info
    landed = closing_question_stats(merged)
    if not landed["has_question"]:
        info["reason"] = "the restored page did not land on the question"
        return candidate, info
    info.update({"restored": True, "question": landed["question"]})
    if verbose:
        print("      \U0001f4ce %s landing restored after an accepted rewrite dropped "
              "it: \"%s\"" % (tag, landed["question"]))
    return merged, info


def rhythm_pass(gen, text: str, tag: str, verbose: bool = True,
                arch: dict | None = None) -> tuple[str, dict]:
    """Bring a narration's long tail down to the niche's rhythm, or keep the original.

    Stage 1 is mechanical and free. Stage 2 asks the model only if run-ons survive,
    and its rewrite is accepted only when it keeps every protected token and keeps
    the length in range — a bad rewrite costs a call, never the story.
    """
    original = text
    before = rhythm_stats(text)
    if before["sentences"] < 5:
        return text, {"applied": False, "reason": "too short to score", "before": before}

    text, fixed = split_to_median(text)
    after_split = rhythm_stats(text)
    if fixed and verbose:
        print(f"      ✂️  {tag} split {fixed} sentence(s): long "
              f"{before['pct_over_hard']}% -> {after_split['pct_over_hard']}%, longest "
              f"{before['longest']} -> {after_split['longest']} words, median "
              f"{before['median']} -> {after_split['median']}")

    # The median is the measure of the vibe, so a draft whose tail is tidy is NOT
    # finished: before this check existed, a draft with every sentence between 12 and
    # 18 words scored pct_over_hard 0, longest 18, and was signed off as "split only"
    # with a median of 15 and no model call ever made.
    if (after_split["pct_over_hard"] <= RHYTHM_MAX_PCT_OVER
            and after_split["longest"] <= RHYTHM_TARGET_LONGEST
            and after_split["median"] <= RHYTHM_MEDIAN_CEILING):
        return text, {"applied": bool(fixed), "stage": "split only", "split_count": fixed,
                      "before": before, "after": after_split}
    if fixed == 0:
        # Nothing to split and still long: a model rewrite is the only remaining lever.
        pass
    before = after_split

    wanted = protected_tokens(text)
    last_after: dict = {}
    reason = "no rewrite was attempted"
    # With the generation-time law in place the splitter usually leaves only an outlier
    # or two, and a model asked to shorten ONE 30-word sentence normally cannot: measured
    # runs had it rejected with "did not shorten any run-on" on both attempts, spending
    # ~6k tokens per artifact against a 200k/day budget. So buy one attempt when the long
    # tail is already inside the band, and two only when the whole draft is still long.
    _needs_work = (after_split["pct_over_hard"] > RHYTHM_MAX_PCT_OVER
                   or after_split["median"] > RHYTHM_MEDIAN_CEILING)
    attempts = (1, 2) if _needs_work else (1,)
    for attempt in attempts:
        sys_p, usr_p = rhythm_prompts(text)
        candidate = gen.chat(sys_p, usr_p, max_tokens=3200, tag=f"{tag}:rhythm")
        after = rhythm_stats(candidate)
        last_after = after
        lost = sorted(wanted - protected_tokens(candidate))
        ratio = len(candidate.split()) / max(1, before["words"])
        if not candidate.strip():
            reason = "empty rewrite"
        elif lost:
            reason = f"rewrite dropped {lost[:4]}"
        elif not 0.6 <= ratio <= 1.15:
            reason = f"rewrite changed length by {(ratio - 1) * 100:+.0f}%"
        elif before["median"] > RHYTHM_MEDIAN_CEILING \
                and after["median"] >= before["median"]:
            # When the MEDIAN is what is wrong, the median is the thing the rewrite has
            # to move. Judged on the tail alone, tonight's origin was accepted on a
            # rewrite that took pct_over_hard 12.2 -> 10.0 and left the median at 15.0
            # exactly as it found it - a pass that fixed nothing the draft was sick of.
            reason = "rewrite left the median at %s (needs under %s)" % (
                after["median"], RHYTHM_MEDIAN_CEILING)
        elif not (after["longest"] < before["longest"]
                  or after["pct_over_hard"] < before["pct_over_hard"]):
            # Returning the text unchanged must not count as a successful pass. Where
            # the median is already acceptable, the long tail is the right judge.
            reason = "rewrite did not shorten any run-on"
        else:
            # Accepted on rhythm, so nothing has checked the landing: see
            # restore_landing(). A rewrite may not trade the landing the account has to
            # have for a shorter tail - a question where one is required, and a statement
            # where the shape lands flat.
            candidate, linfo = restore_landing(text, candidate, tag, verbose, arch)
            if verbose:
                print(f"      🥁 {tag} rhythm rewrite: long {before['pct_over_hard']}% -> "
                      f"{after['pct_over_hard']}%, longest {before['longest']} -> "
                      f"{after['longest']} words, median {before['median']} -> {after['median']}")
            return candidate, {"applied": True, "stage": "model rewrite", "attempts": attempt,
                               "before": original and rhythm_stats(original), "after": after,
                               "landing": linfo}
        if verbose:
            print(f"      ↻ {tag} rhythm rewrite rejected ({reason}) — "
                  f"{'retrying' if attempt < max(attempts) else 'keeping the split text'}")
    return text, {"applied": bool(fixed), "stage": "split only — rewrite rejected",
                  "reason": reason,
                  "split_count": fixed, "before": rhythm_stats(original),
                  # `text` is what was kept — the rejected candidate is discarded — so
                  # report ITS stats. Reporting the candidate's stats claimed a saved
                  # file was 670 words when it was 680, which made the manifest
                  # disagree with the file on disk. The rejected numbers are kept
                  # alongside, labelled.
                  "after": rhythm_stats(text), "rejected_candidate": last_after}


# ---------------------------------------------------------------------------
# repair pass — correction happens here, after generation
# ---------------------------------------------------------------------------
# The writer is no longer given a sentence law. It writes the story, and this fixes
# what the deterministic audit can prove is wrong. A repair is accepted only when the
# audit's own violation count actually FALLS and every number, price, date and name
# survives, so correcting the prose can never cost the story its evidence.
def violation_count(a: dict, tag: str = "", arch: dict | None = None) -> int:
    n = (a.get("simile_total", 0)
         + len(a.get("hyperbole_present") or [])
         + len(a.get("advice_ending_present") or [])
         + a.get("reaction_only_sentences", 0)
         + a.get("restated_sentences", 0)
         # Padding is a violation like any other, so a repair that removes room
         # counts as an improvement and is kept.
         + a.get("filler_sentences", 0)
         # Counted here so a rewrite that joins the fragment counts as an
         # improvement and is kept - see repair_pass(), which keeps a rewrite
         # only when it lowers this number.
         + a.get("stray_openers", 0)
         + (1 if a.get("pct_sentences_over_hard", 0) > RHYTHM_MAX_PCT_OVER else 0))
    # Remorse is only meaningful in the villain account - see remorse_stats().
    if "villain" in (tag or ""):
        n += (a.get("defused_own_sentences", 0)
              + a.get("excess_excuses", 0)
              + a.get("guilt_denial_sentences", 0)
              + remorse_shape_penalty(a))
    # One onlooker or several is a casting fact, not a style opinion - see
    # onlooker_shape_penalty().
    if "bystander" in (tag or ""):
        n += onlooker_shape_penalty(a)
    # The narrator's account opens by grounding the listener in what came before -
    # see backstory_stats(). A casting fact for the origin only.
    if "origin" in (tag or ""):
        n += backstory_penalty(a)
    # The narrator's account and the onlooker's account close on a question put to the
    # viewer; the villain's account is exempt because it closes on its admission. A shape
    # that lands on a statement is the mirror image: the question is the fault, and it is
    # counted here so that repair_pass() can spend one call getting the last line back.
    if _question_tagged(tag, arch):
        n += question_penalty(a)
    elif closes_on_statement(arch) and a.get("has_closing_question"):
        n += 1
    return n


def repair_brief(a: dict, tag: str = "", arch: dict | None = None) -> list:
    """The audit's findings, phrased as edits the model can act on."""
    issues = []
    if closes_on_statement(arch) and a.get("has_closing_question"):
        issues.append("this shape never puts a question to the viewer, and the account "
                      "ends on one. Rewrite the LAST line only, as a flat statement of "
                      "two or three words, or one line that throws what the narrator did "
                      "back at the tiny thing that started it. No question mark in the "
                      "last paragraph, no lesson, no apology.")
    elif _question_tagged(tag, arch):
        if not a.get("has_closing_question"):
            issues.append("the account does not end on a question put to the viewer. Its "
                          "LAST line has to be ONE question in this story's own words - "
                          "not a summary, not a lesson, and never a cliffhanger or a tease.")
        elif a.get("closing_question_repeat"):
            _prior = (a.get("closing_question_repeat_of")
                      or a.get("closing_question") or "")
            issues.append("the closing question \"%s\" has already been used in an "
                          "earlier story. Ask a different one that only this story can "
                          "ask." % _prior)
    if a.get("advice_ending_present"):
        issues.append("the ending states a lesson (%s). Replace it with the last thing "
                      "that actually happened." % ", ".join(a["advice_ending_present"]))
    if a.get("simile_total"):
        issues.append("%d comparison(s) present: %s. Say what each thing WAS instead."
                      % (a["simile_total"], "; ".join(a.get("simile_examples") or [])))
    if a.get("hyperbole_present"):
        issues.append("hyperbole present: %s. Name the actual thing that happened."
                      % ", ".join(a["hyperbole_present"]))
    if a.get("reaction_only_sentences"):
        issues.append("%d sentence(s) only report a feeling: %s. Attach each one to an "
                      "action." % (a["reaction_only_sentences"],
                                   "; ".join(a.get("reaction_only_examples") or [])))
    if a.get("filler_pct", 0.0) > FILLER_MAX_PCT:
        issues.append("%.1f%% of this account is sentences where nobody is present "
                      "and nothing happens (%s). Delete each one, and give the space "
                      "to a beat that is already in the story: what a person did, "
                      "said, or was told. Do not replace it with another description "
                      "of the room."
                      % (a["filler_pct"],
                         "; ".join(a.get("filler_examples") or [])[:260]))
    if a.get("commentary_pct", 0.0) > COMMENTARY_MAX_PCT:
        issues.append("%.1f%% of this account is the narrator thinking out loud - a "
                      "first-person opinion with no number, quote or name in it (%s). "
                      "Each one either states a fact the viewer can check or gets cut; "
                      "do not replace it with another opinion."
                      % (a["commentary_pct"],
                         "; ".join(a.get("commentary_examples") or [])[:280]))
    if a.get("restated_sentences"):
        issues.append("%d sentence(s) restate something the viewer already has: %s. Cut "
                      "or replace them." % (a["restated_sentences"],
                                            "; ".join(a.get("restated_examples") or [])))
    if a.get("pct_sentences_over_hard", 0) > RHYTHM_MAX_PCT_OVER:
        issues.append("%.0f%% of sentences run past %d words. Split them at their clause "
                      "joints." % (a["pct_sentences_over_hard"], RHYTHM_HARD_MAX))
    if a.get("stray_openers"):
        issues.append("%d sentence(s) here is not a sentence: a full stop cuts it in "
                      "half and the part after the period has no verb of its own, so "
                      "it hangs off the line before it. Join each one to the sentence "
                      "it belongs to, or give it a verb of its own, using only words "
                      "that are already in the text. The boundary: %s"
                      % (a["stray_openers"],
                         "; ".join(a.get("stray_opener_examples") or [])))
    if "villain" in (tag or ""):
        if not a.get("own_sentences"):
            issues.append("The account never admits anything - it only explains. Open it "
                          "by naming what they did and that it was wrong, in their "
                          "own words, using only facts already in this text.")
        if a.get("defused_own_sentences"):
            issues.append("%d sentence(s) admit something and cancel it in the "
                          "same breath: %s. Split each into two sentences - the "
                          "admission first, then the excuse - and let the "
                          "admission stand."
                          % (a["defused_own_sentences"],
                             "; ".join(a.get("defused_examples") or [])))
        if a.get("excess_excuses"):
            issues.append("The account excuses far more than it owns (%d own / %d "
                          "excusing sentence(s)). State the wrong plainly in its "
                          "own sentence, and cut the excuses down."
                          % (a.get("own_sentences", 0),
                             a.get("justify_sentences", 0)))
        issues.extend(remorse_shape_issues(a))
    if "bystander" in (tag or ""):
        issues.extend(onlooker_shape_issues(a))
    if "origin" in (tag or ""):
        issues.extend(backstory_issues(a))
    return issues


def repair_prompts(text: str, issues: list) -> tuple[str, str]:
    system = ("You are a line editor for a spoken first-person story. You fix exactly the "
              "problems you are given and change nothing else. You never add, remove, "
              "reorder or invent any fact, name, number, date, price or line of dialogue, "
              "and you never add commentary or comparisons. The ONE exception is the closing question: keep it exactly if the text already ends on one, and write it as the last line when the brief asks for it. It is the last line of these accounts, never an addition to the middle.\n\n"
              + SENTENCE_LAW)
    user = ("Fix ONLY these problems:\n" + "\n".join("- " + i for i in issues)
            + "\n\nKeep every event, character, number, date, price and quoted line "
              "exactly as written, in the same order. Keep the length within 20% of the "
              "original. Do not add new events to fix a feeling sentence - rewrite it "
              "around what is already there.\n"
              "Return the full corrected text only: no preamble, no notes.\n\nTEXT:\n"
            + text)
    return system, user


def salvage_landing(text: str, candidate: str, tag: str = "",
                    verbose: bool = True,
                    arch: dict | None = None) -> tuple[str, dict]:
    """Rescue a required closing question out of a rewrite that was rejected whole.

    WHY THIS EXISTS. The fact guard rejects a rewrite in one piece, and that is the
    right call for the BODY: a rewrite that drops '$85,' must not be adopted, or the
    evidence these stories run on leaks away a paragraph at a time. But the closing
    question is not the body, and on the two accounts that must land on one it is
    MANDATORY (see _question_tagged). Measured on a 120b family: the origin's repair
    fixed three violations including the landing, was vetoed for a single lost price,
    and the account shipped with no landing at all - the one element the rules call
    mandatory became collateral damage of a guard that exists for something else.

    So the body is kept BYTE-IDENTICAL and only the rejected rewrite's last line is
    taken. That cannot violate the guard it tripped: a question introduces no number,
    date, price or name, and appending it cannot drop one. It is then re-audited
    rather than assumed, and the promise that the body never moved is checked rather
    than trusted - the same discipline the guard itself applies.
    """
    info: dict = {"salvaged": False, "question": ""}
    if not _question_tagged(tag, arch):
        info["reason"] = "this account does not have to land on a question"
        return text, info
    if closing_question_stats(text)["has_question"]:
        info["reason"] = "the draft already lands on a question"
        return text, info
    grown = closing_question_stats(candidate)
    if not grown["has_question"]:
        info["reason"] = "the rejected rewrite had no closing question either"
        return text, info
    body = (text or "").rstrip()
    merged = body + "\n\n" + grown["question"].strip()
    # Checked, not assumed: the body has to be untouched and no protected fact may be
    # gone. A subset test, not equality, because a question naming somebody ADDS a
    # name, and adding a name was never the failure mode this guard exists to stop.
    if not merged.startswith(body) or not protected_tokens(text) <= protected_tokens(merged):
        info["reason"] = "the merged page did not preserve the draft's facts"
        return text, info
    landed = closing_question_stats(merged)
    if not landed["has_question"]:
        info["reason"] = "the merged page did not land on the question"
        return text, info
    info.update({"salvaged": True, "question": landed["question"]})
    if verbose:
        print("      \U0001f4ce %s landing salvaged from the rejected rewrite: \"%s\""
              % (tag, landed["question"]))
    return merged, info


def repair_pass(gen, text: str, tag: str, verbose: bool = True,
                scene: dict | None = None,
                used_questions: list | None = None,
                bible: dict | None = None,
                arch: dict | None = None) -> tuple[str, dict]:
    """One measured correction of the things the audit can prove are wrong."""
    before = stamp_questions(audit_text(text, scene, bible), used_questions)
    issues = repair_brief(before, tag, arch)
    n_before = violation_count(before, tag, arch)
    info: dict = {"applied": False, "violations_before": n_before, "issues": issues}
    if not issues:
        info["reason"] = "audit clean - no call needed"
        return text, info
    if before["sentences"] < 5:
        info["reason"] = "too short to score or repair"
        return text, info

    sys_p, usr_p = repair_prompts(text, issues)
    # A repair rewrites most of the text, so it needs the whole draft's worth of
    # tokens. 2,400 was tried and the reply came back truncated on a 2.5k-character
    # story, which cost a second call to retry at 4,800.
    candidate = gen.chat(sys_p, usr_p, max_tokens=4000, tag="%s:repair" % tag)
    after = stamp_questions(audit_text(candidate, scene, bible), used_questions)
    n_after = violation_count(after, tag, arch)
    info["violations_after"] = n_after
    lost = sorted(protected_tokens(text) - protected_tokens(candidate))
    ratio = len(candidate.split()) / max(1, len(text.split()))
    if not candidate.strip():
        reason = "empty rewrite"
    elif lost:
        reason = "rewrite dropped %s" % lost[:4]
    elif not 0.8 <= ratio <= 1.2:
        reason = "rewrite changed length by %+.0f%%" % ((ratio - 1) * 100)
    elif n_after >= n_before:
        reason = "rewrite did not reduce the violations (%d -> %d)" % (n_before, n_after)
    else:
        # `n_after < n_before` is a judgement about the body, and a rewrite can fix a
        # simile while deleting the last line: see restore_landing().
        candidate, linfo = restore_landing(text, candidate, tag, verbose, arch)
        if verbose:
            print("      \U0001f9f9 %s repair: violations %d -> %d"
                  % (tag, n_before, n_after))
        info.update({"applied": True, "fixed": n_before - n_after, "landing": linfo})
        return candidate, info
    if verbose:
        print("      \u21bb %s repair rejected (%s) - keeping the draft" % (tag, reason))
    info["reason"] = reason
    # The rejection is right for the BODY and wrong for the LANDING - see
    # salvage_landing(). The body stays byte-identical, so nothing the guard was
    # protecting can be affected by taking only the last line.
    text, sinfo = salvage_landing(text, candidate, tag, verbose, arch)
    info["landing"] = sinfo
    return text, info


def remorse_shortfall(a: dict) -> int:
    """What is missing from a villain's confession, as a count. 0 means it lands.

    The spine is counted here and not only advised, because remorse_pass() is
    skipped entirely when this returns 0 - so a right-looking ratio with every
    admission bunched at the top would otherwise never be repaired. Measured on
    the first family written under the spine, the account ran its excuse block
    past its own close and finished on a grievance.
    """
    return ((1 if not a.get("own_sentences") else 0)
            + a.get("guilt_denial_sentences", 0)
            + remorse_shape_penalty(a))


def remorse_issues(a: dict) -> list:
    issues = []
    if not a.get("own_sentences"):
        issues.append("The account never admits the wrong. It explains, excuses and "
                      "defends, but it never says what it did.")
    if a.get("guilt_denial_sentences"):
        issues.append("%d sentence(s) refuse remorse outright: %s."
                      % (a["guilt_denial_sentences"],
                         "; ".join(a.get("guilt_denial_examples") or [])))
    issues.extend(remorse_shape_issues(a))
    return issues


def remorse_prompts(text: str, issues: list) -> tuple[str, str]:
    system = ("You are editing one thing in a villain's spoken first-person account: its "
              "confession. You fix only the problems you are given and change nothing "
              "else. You never add, remove or invent an event, name, number, date, price "
              "or line of dialogue - every admission must be built from facts already in "
              "the text.\n\n" + SENTENCE_LAW)
    user = ("Fix ONLY these problems:\n" + "\n".join("- " + i for i in issues)
            + "\n\nHow to fix it:\n"
              "- Make the account OPEN by naming what they did and that it was wrong, in "
              "their own words, in the first two or three sentences.\n"
              "- That admission is a full stop, not a clause: no \"but\", no \"because\", "
              "no \"I only\", and no excuse inside it.\n"
              "- Replace any refusal of remorse with the feeling they actually had.\n"
              "- The spine, in order: one or two admissions to open; then the "
              "excuses gathered in the middle; then an admission again before the "
              "end, closing on the plainest admission they make. Admissions "
              "bookend the excuses - and the excuses never come before the first "
              "admission.\n"
              "- The excuses must be more than one kind. Mix any of these as "
              "thoughts, never as wording: that nobody could understand how "
              "complicated it was; that they were the reasonable one taking the "
              "high road; that anyone in their position would have done the same; "
              "that the other person had earned it; that someone had to be shown "
              "where the power really sat.\n"
              "- Keep whatever justification follows, and keep every fact, name, number "
              "and date exactly as written, in the same order.\n"
              "- Keep the length within 20% of the original.\n"
              "Return the full corrected text only: no preamble, no notes.\n\nTEXT:\n"
            + text)
    return system, user


def remorse_pass(gen, text: str, verbose: bool = True,
                 bible: dict | None = None) -> tuple[str, dict]:
    """One focused attempt to give a villain account the confession it does not have.

    Kept separate from repair_pass() because that pass optimises a single combined
    violation count, and on a loose draft the rhythm and restatement counts drown a
    missing confession: measured on a 20b family, the repair was rejected at "27 -> 27"
    and never touched the admission. This pass has one objective, and is accepted only
    if that objective actually improved - the same rule that governs the repair pass.
    """
    before = audit_text(text, bible=bible)
    short_before = remorse_shortfall(before)
    issues = remorse_issues(before)
    info: dict = {"applied": False, "shortfall_before": short_before, "issues": issues}
    if not issues:
        info["reason"] = "villain already owns the wrong"
        return text, info
    if before["sentences"] < 5:
        info["reason"] = "too short to score or repair"
        return text, info

    sys_p, usr_p = remorse_prompts(text, issues)
    candidate = gen.chat(sys_p, usr_p, max_tokens=4000, tag="villain_pov:remorse")
    after = audit_text(candidate, bible=bible)
    short_after = remorse_shortfall(after)
    info["shortfall_after"] = short_after
    lost = sorted(protected_tokens(text) - protected_tokens(candidate))
    ratio = len(candidate.split()) / max(1, len(text.split()))
    if not candidate.strip():
        reason = "empty rewrite"
    elif lost:
        reason = "rewrite dropped %s" % lost[:4]
    elif not 0.8 <= ratio <= 1.2:
        reason = "rewrite changed length by %+.0f%%" % ((ratio - 1) * 100)
    elif short_after >= short_before:
        reason = ("rewrite did not add a confession (%d -> %d)"
                  % (short_before, short_after))
    else:
        if verbose:
            print("      villain remorse: shortfall %d -> %d" % (short_before, short_after))
        info["applied"] = True
        return candidate, info
    if verbose:
        print("      villain remorse rejected (%s) - keeping the draft" % reason)
    info["reason"] = reason
    return text, info


def _length_guard_once(gen, text: str, tag: str = "origin",
                       verbose: bool = True,
                       arch: dict | None = None,
                       note: str = "") -> tuple[str, dict]:
    """Hold a draft inside its word contract, or keep it and say why it could not.

    Every account is guarded, each against its OWN band, read from its tag, and every
    account is a three-minute video (2:45-3:00, usually landing at 2:57-3:00). A draft
    that already lands inside
    its band costs zero calls - the guard only buys one when something is actually out
    of contract, so the band and the number in the prompt cannot drift apart.

    A reply is accepted only when it is in band AND still carries every number, price,
    date and name the draft had, so a "make it longer" instruction can never quietly
    drop the evidence these stories depend on.
    """
    lo, hi = word_band(tag)
    before_words = len((text or "").split())
    info: dict = {"applied": False, "before": before_words, "after": before_words,
                  "band": [lo, hi], "minutes": minutes_label(before_words)}
    if not (text or "").strip():
        info["reason"] = "empty draft"
        return text, info
    if lo <= before_words <= hi:
        info["reason"] = f"already in range ({lo}-{hi})"
        info["in_contract"] = True
        info["skipped"] = True
        return text, info

    short = before_words < lo
    wanted = protected_tokens(text)
    system = ("You adjust a first-person spoken story so it lands inside its word "
              "contract, and you change nothing else. You never add or remove a "
              "character, an event, a number, a date, a price or a line of dialogue, and "
              "you never add commentary or comparisons. The ONE exception is the closing question: keep it exactly if the text already ends on one, and write it as the last line when the brief asks for it. It is the last line of these accounts, never an addition to the middle.\n\n"
              + SENTENCE_LAW)
    # MEASURED, and the reason this paragraph exists: the brief used to name the band
    # and nothing else, so an account five words under the floor came back at 787 and
    # 776 - a hundred words of new paragraph for a five-word gap - and was rejected
    # twice. A range is not an instruction. The target is the middle of the band, and
    # the gap is stated in the account's own sentences, so a reply aimed at it has
    # room to be a little wrong and still land inside.
    target = (lo + hi) // 2
    _sents = [s for s in split_sentences(text) if s.strip()]
    _per = before_words / max(1, len(_sents))
    _delta = target - before_words
    _n_sent = max(1, int(round(abs(_delta) / max(4.0, _per))))
    head = (f"The story below is {before_words} words - about "
            f"{minutes_label(before_words)} of narration. It has to land between "
            f"{lo} and {hi} words: {minutes_label(lo)} to {minutes_label(hi)} at this "
            f"channel's measured {WORDS_PER_MINUTE} words per minute. A reply outside "
            f"that band is thrown away and the story ships as it stands.\n"
            f"AIM FOR {target} WORDS - the middle of the band, so a small error either "
            f"way still lands inside it. From here that is "
            f"{'add' if _delta > 0 else 'cut'} {abs(_delta)} words: about {_n_sent} "
            f"sentence(s) at this account's own {_per:.0f} words per sentence. Stop "
            f"when you reach it. Add or cut nothing else.")
    if short:
        ask = (head + "\n\nHOW TO LENGTHEN IT\n"
               "- Add depth to the beats that are already there. Say what the narrator "
               "was doing, what they noticed, and what was said, in the order it "
               "happened.\n"
               "- Add no new character, no new event, and no new number, date or "
               "price.\n"
               "- Do not repeat the same point in different words to pad the count.\n"
               "- Never stretch a sentence to carry the extra words. Add sentences.\n"
               "- Do not add a new paragraph, scene, character or event. Extend the "
               "beats that are already on the page, then stop at the target.")
    else:
        ask = (head + "\n\nHOW TO SHORTEN IT\n"
               "- Cut repetition first: any sentence that restates the one before it "
               "goes, and any detail that does not move the story goes.\n"
               "- Keep every event, every piece of evidence, and the ending.\n"
               "- Keep every number, date, price and name exactly as written.\n"
               "- Cut whole sentences and details, not words out of sentences, and "
               "stop at the target.")
    if note:
        # The second attempt is the whole point of a retry: it knows how far short
        # the first one came back, which is the one thing the first attempt could
        # not know.
        ask = ask + "\n\n" + note
    user = (ask + "\n\nRULES\n"
            "- Keep every existing fact, name, number, date, price and quoted line "
            "exactly as written.\n"
            "- Keep the order of events. Contradict nothing.\n"
            "- Return the full story only: no preamble, no headings, no notes.\n\n"
            f"STORY:\n{text}")

    candidate = gen.chat(system, user, max_tokens=3200, tag=f"{tag}:length")
    after_words = len(candidate.split())
    # Only a lengthening can pad, so the check is only run on that direction.
    pad = filler_added(text, candidate) if short else {"sentences": [], "count": 0, "words": 0}
    ratio = after_words / max(1, before_words)
    lost = sorted(wanted - protected_tokens(candidate))
    if not candidate.strip():
        reason = "empty rewrite"
    elif lost:
        reason = f"rewrite dropped {lost[:4]}"
    elif not (lo <= after_words <= hi):
        reason = (f"still out of contract ({after_words} words = "
                  f"{minutes_label(after_words)}, band {lo}-{hi})")
    elif short and ratio <= 1.0:
        reason = "asked to lengthen, came back no longer"
    elif not short and ratio > 1.0:
        reason = "asked to shorten, came back longer"
    elif pad["words"] > FILLER_NEW_WORDS_MAX:
        # The failure the contract invited: it is in band, and every word it added
        # is scenery. In contract and not a story is not a pass.
        reason = ("the %d words it added are room, not story: %s"
                  % (pad["words"], "; ".join(pad["sentences"])[:120]))
    else:
        # In range and fact-clean is still not a judgement about the landing.
        candidate, linfo = restore_landing(text, candidate, tag, verbose, arch)
        if verbose:
            print(f"      \U0001f4cf {tag} length guard: {before_words} -> "
                  f"{after_words} words ({minutes_label(after_words)} of narration, "
                  f"band {minutes_label(lo)}-{minutes_label(hi)})")
        return candidate, {"applied": True, "before": before_words,
                           "after": after_words, "band": [lo, hi],
                           "minutes": minutes_label(after_words), "landing": linfo}
    if verbose:
        print(f"      \u21bb {tag} length guard rejected ({reason}) — keeping the draft "
              f"as written")
    info["reason"] = reason
    info["filler_added"] = pad
    # Same rule as repair_pass: a length rewrite is rejected whole, and the landing
    # must not ride along with it. See salvage_landing().
    text, sinfo = salvage_landing(text, candidate, tag, verbose, arch)
    info["landing"] = sinfo
    return text, info


def length_guard(gen, text: str, tag: str = "origin",
                 verbose: bool = True,
                 arch: dict | None = None, attempts: int = 2) -> tuple[str, dict]:
    """Hold a draft inside its word contract, and say so when it will not go.

    One attempt was the old rule, and it is why most of the accounts on disk miss a
    band the code calls hard: "add depth" produces eighty words, not the two hundred
    a 500-word draft needs, and the guard then kept the short draft and filed the
    reason as a note. Two attempts, with the second told exactly how far short the
    first came back, is the cheapest change that can close a gap that size.

    `failed` is the honest part. An account that is still outside its band after
    every attempt is out of contract, and the run report now says that in the same
    breath as the word count rather than leaving it to be noticed.
    """
    lo, hi = word_band(tag)
    before = len((text or "").split())
    out = text
    info: dict = {"applied": False, "before": before, "after": before,
                  "band": [lo, hi], "attempts": 0, "tried": []}
    note = ""
    tried: list = []
    for attempt in range(1, max(1, int(attempts)) + 1):
        out, info = _length_guard_once(gen, text, tag, verbose, arch, note=note)
        info["attempts"] = 0 if info.get("skipped") else attempt
        tried.append({"words": info.get("after"), "reason": info.get("reason")})
        info["tried"] = tried
        if info.get("applied") or info.get("in_contract"):
            break
        after = int(info.get("after") or 0)
        _pad = info.get("filler_added") or {}
        if _pad.get("words"):
            # Naming the sentences is the point of the retry: "don't pad" is advice,
            # and a quoted line is an edit.
            note = ("THE LAST ATTEMPT WAS PADDED. These lines it added describe the "
                    "room and nobody does anything in them: %s. Delete every one of "
                    "them and put a person doing something in its place - what the "
                    "narrator did, said, or saw somebody do. Attempt %d of %d."
                    % ("; ".join(_pad.get("sentences") or [])[:400],
                       attempt + 1, attempts))
        elif after < lo:
            note = ("THE LAST ATTEMPT CAME BACK AT %d WORDS - still %d short of the "
                    "%d floor. Add whole sentences to the beats that are already "
                    "there; do not stretch a sentence that exists. Attempt %d of %d."
                    % (after, lo - after, lo, attempt + 1, attempts))
        elif after > hi:
            note = ("THE LAST ATTEMPT CAME BACK AT %d WORDS - %d over the %d ceiling. "
                    "Cut repetition and restatement first. Attempt %d of %d."
                    % (after, after - hi, hi, attempt + 1, attempts))
        else:
            note = ("THE LAST ATTEMPT WAS REJECTED: %s. Do not repeat that fault. "
                    "Attempt %d of %d." % (info.get("reason"), attempt + 1, attempts))

    words = len((out or "").split())
    info["after"] = words
    info["short_by"] = max(0, lo - words)
    info["over_by"] = max(0, words - hi)
    info["in_contract"] = info["short_by"] == 0 and info["over_by"] == 0
    info["failed"] = not info["in_contract"]
    if info["failed"] and verbose:
        print("      \U0001f6a9 %s length contract NOT met: %d words, %d short of "
              "%d, after %d attempt(s)"
              % (tag, words, info["short_by"], lo, info["attempts"]))
    return out, info


# ---------------------------------------------------------------------------
# prompts
# ---------------------------------------------------------------------------

BIBLE_FIELDS = '''  "family_title": short working title,
  "archetype": the archetype label you were given,
  "premise_summary": the premise in one sentence,
  "narrator": {"name", "age", "job", "one_line_situation"},
  "villain": {"name", "relationship", "motive_that_makes_sense", "what_they_want"},
  "side_characters": [{"name", "role", "what_they_saw"}] (1-2 of them),
  "setting": place and time, concrete,
  "backstory": {"narrator_before": the ordinary life already running before any of this starts - job, age, who depends on them, "relation": who the other main person is to the narrator AND how long that goes back, "stake": what the narrator stood to lose, "last_normal_day": one concrete ordinary detail from just before it started},
  "the_injustice": one paragraph,
  "escalation_ladder": [4-6 steps, each one worse and concrete],
  "powerlessness_beat": the public humiliation, one paragraph,
  "evidence": [3-5 specific things the narrator collects],
  "vindication": one paragraph, earned not cruel,
  "anchors": [5-8 concrete details: numbers, dates, prices, objects, one line of dialogue],
  "villains_secret": one thing only the villain knows that re-frames the story,
  "series_hooks": [2-3 ways this family continues as other characters' POVs]'''


def _json_contract(fields: str) -> str:
    return ("Reply with ONE JSON object and nothing else — no prose, no markdown fence.\n"
            f"It must contain exactly these keys:\n{fields}")


def bible_prompts(arch: dict, premise: dict, seed: str | None,
                  style_card: dict | None, avoid_names: list[str]) -> tuple[str, str]:
    _bible_note = str(arch.get("bible_note") or "").strip()
    _bible_block = (
        "\n\nSHAPE OVERRIDE (THE ENDING OF THIS SHAPE IS THE VILLAIN'S "
        "CONSEQUENCE, NOT THE NARRATOR'S WIN. Where 'Vindication type' below "
        "describes the narrator's gain, that gain is the SECOND thing. The turn "
        "is what happens to the person who did it - external, on a record a real "
        "system keeps, named on the page, and still in force on the last line.\n"
        + _bible_note + ")\n") if _bible_note else ""
    _spine_default = (
        "1. The narrator has a real claim (years served, an animal, a home, a contract).\n"
        "2. A named villain with a plausible motive does a series of ESCALATIONS, each one\n"
        "   worse than the last, each one something a person could actually do.\n"
        "3. A POWERLESSNESS beat: the narrator is humiliated and nobody believes them. This is\n"
        "   the moment the audience shares, so it must be specific and public.\n"
        "4. The narrator gathers something concrete \u2014 dates, records, receipts, witnesses.\n"
        "5. A vindication the narrator EARNED, that leaves them whole rather than cruel.")
    _spine = str(arch.get("bible_spine") or "").strip() or _spine_default
    _ev_field = str(arch.get("evidence_field") or "").strip()
    _fields = (BIBLE_FIELDS.replace(
        '"evidence": [3-5 specific things the narrator collects]',
        _ev_field) if _ev_field else BIBLE_FIELDS)
    extra = ""
    if seed:
        extra += f"\nBackground supplied by the user (use it if it fits): {seed}"
    if avoid_names:
        extra += ("\nNames already used across this channel's stories — choose DIFFERENT "
                  "names: " + ", ".join(sorted(set(avoid_names))[:40]))
    system = f"""You are the story architect for a faceless short-form channel that tells \
first-person Reddit-style stories. Turn ONE premise into the STORY BIBLE for a story \
family: the narrator's story plus the follow-ups told from other characters' viewpoints.

{SAFETY}

{style_block(style_card)}

An emotional story on this channel is not a topic — it is a SPINE:
{_spine}
{_bible_block}

THE BACK STORY IS PART OF THE BIBLE, because all three accounts share it and the
narrator's account opens on it:
- Give the narrator a life that was already running, and a relationship with a real
  HISTORY - a duration, not a label. "My brother" is a label; "my brother, who took
  me in for the two years I was broke" is a history.
- The narrator's account grounds the listener in 2-4 sentences of it before the
  injustice lands, so write it as facts: who they were, who the other person was to
  them and for how long, and what was about to break.
- Nothing in it may be decoration. Every fact is either paid off by the escalation, or
  it is the thing the injustice destroys.

THE CAST IS FIXED BY THE PREMISE. The villain IS {premise['villain']} - a
specific relationship to the narrator, not a placeholder - and the narrator IS
{premise['narrator_role']}. The archetype tells you the SHAPE of the story; it never
changes who did it. When the shape implies a culprit of its own (favouritism implies
a favoured sibling, a theft implies a neighbour), write that shape ONTO the cast the
premise names - never the other way round. Two families had to be re-forged into a
different story because this bible quietly replaced the assigned villain with the
one the shape suggested.

THE WRONG IS ALREADY DECIDED (the rule the 20 November run broke). The premise
names one injustice and that is the only wrong this family is about. The
`the_injustice` field must stage THAT wrong - the same act, by the same person,
against the same narrator - with all the detail, escalation and aftermath the
shape needs. You may deepen it; you may not replace it with a grievance of your
own (a broken appliance, an unpaid bill, a rule, a mess, a different betrayal).
A bible that writes its own wrong is thrown away and written again, because the
story built on it would be faithful to a wrong nobody assigned.

{_json_contract(_fields)}"""
    user = (f"Archetype: {arch['label']}\n"
            f"Shape: {arch['frame']}\n"
            f"Injustice type: {arch['injustice']}\n"
            f"Vindication type: {arch['vindication']}"
            + ("  [OVERRIDDEN for this shape: this is the narrator's SECONDARY "
               "gain only. The turn is the villain's consequence - external, on a "
               "record a real system keeps, still in force on the last line. A "
               "bible that pays the narrator and lets the villain walk is "
               "rejected.]" if _bible_note else "")
            + "\n"
            f"Suggested cast: {arch['cast']}\n"
            f"Evidence it works on this channel: {arch['evidence']}\n\n"
            f"THE PREMISE (this is fixed — build the bible on it):\n{summary_line(premise)}\n"
            f"THE ASSIGNED WRONG, WORD FOR WORD: \"{premise.get('injustice')}\"\n"
            "`the_injustice` must be this wrong happening to this narrator, stated "
            "in your own words in its first sentence; the rest of the paragraph is "
            "how it happens."
            + extra)
    return system, user


# Words that carry no identifying weight in a villain's role. Deliberately small:
# a relationship is short ("a mother-in-law", "ex-partner and next-door neighbour"),
# so a single shared content word is already evidence the cast was kept.
_CAST_STOP = frozenset((
    "the", "a", "an", "of", "my", "his", "her", "their", "our", "who", "that",
    "which", "and", "to", "at", "in", "on", "for", "with", "former", "best"))


def _cast_tokens(text) -> set:
    return {w for w in re.findall(r"[a-z']+", str(text).lower())
            if w not in _CAST_STOP and len(w) > 2}


def bible_off_premise(bible: dict, premise: dict) -> list:
    """Wheels the bible replaced with a cast of its own.

    Returns one entry per replaced wheel, empty when the cast was kept. A bible
    with no relationship recorded is not judged: there is nothing to compare, and
    inventing a mismatch would cost a call for nothing.
    """
    out = []
    wrote = str(((bible or {}).get("villain") or {}).get("relationship") or "").strip()
    assigned = str((premise or {}).get("villain") or "").strip()
    if wrote and assigned and not (_cast_tokens(wrote) & _cast_tokens(assigned)):
        out.append({"field": "villain", "assigned": assigned, "wrote": wrote})
    return out


_FIDELITY = None


def _fidelity():
    """The shared concept lexicon, if it can be reached from here.

    forge_bible_fidelity.py sits above this folder and is the file that decides
    whether a story staged a trait. The wrong-versus-bible check has the same job
    on a shorter text, so it borrows that lexicon instead of growing a second
    one. The file is dev-only and optional: without it the check falls back to
    exact words, which still catches a wholly different grievance.
    """
    global _FIDELITY
    if _FIDELITY is None:
        try:
            sys.path.insert(0, str(HERE.parent))
            import forge_bible_fidelity as _mod
            _FIDELITY = _mod
        except Exception:
            _FIDELITY = False
    return _FIDELITY or None


def _wrong_concepts(text: str) -> set:
    fid = _fidelity()
    if fid is not None:
        return fid.concepts(text)
    return {w for w in re.findall(r"[a-z']{4,}", str(text or "").lower())}


def _wrong_specific(text: str) -> set:
    """Only the concepts worth 1.0 - the event, not the mood.

    "never" is in the unfair family and "family" in the generic one; either would
    let a substituted grievance pass by sharing one word with the assigned wrong.
    The concepts that name an event are the ones that have to match.
    """
    fid = _fidelity()
    got = _wrong_concepts(text)
    if fid is None:
        return got
    return {c for c in got if fid.WEIGHT_OF.get(c, fid.UNKNOWN_WEIGHT) >= 1.0}


def bible_wrong_off_premise(bible: dict, premise: dict) -> list:
    """The bible staged a different wrong from the one the premise assigned.

    Same shape as bible_off_premise, for the same reason: the archetype suggests a
    grievance of its own - petty_domestic suggests a broken thing in the flat - and
    the 20 November run wrote exactly that. Its premise said "finishes the last of
    everything and never replaces it" and its bible staged a washing machine nobody
    repaired, so both accounts were faithful to a wrong nobody had asked for. A
    bible with no injustice, or one too thin to compare, is not judged: inventing a
    mismatch there would cost a corrective call for nothing.
    """
    wrote = str((bible or {}).get("the_injustice") or "").strip()
    assigned = str((premise or {}).get("injustice") or "").strip()
    if not wrote or not assigned:
        return []
    want, got = _wrong_specific(assigned), _wrong_concepts(wrote)
    if len(want) < 2 or not got or (want & got):
        return []
    return [{"field": "the_injustice", "assigned": assigned, "wrote": wrote[:240]}]


def shape_arithmetic() -> str:
    """The peak's position in WORDS, from the constants the measurement uses.

    Rule 4 has always said "around 60-85% through, never earlier" and the family that
    exposed the arc problem still put its peak at 45.9%, with a setup running to 36.7% of
    501 words. Prose did not bind there; the sentence law measured the same thing (30.3%
    over-long sentences written unbriefed, 11.8% once the writer had the numbers). So the
    writer is handed the sum, at both ends of the length band.
    """
    aim = (ARC_CLIMAX_MIN_PCT + ARC_CLIMAX_MAX_PCT) / 2.0
    lines = []
    # Both ends of the band the origin actually WRITES to, not both ends of the
    # hard contract - the peak's position is a share of the story being written.
    for words in (ORIGIN_TARGET_MIN_WORDS, ORIGIN_MAX_WORDS):
        lines.append("%d-word story: the setup is done by word %d, and the peak lands "
                     "between words %d and %d - aim for about word %d"
                     % (words, round(ARC_HOOK_MAX_PCT / 100.0 * words),
                        round(ARC_CLIMAX_MIN_PCT / 100.0 * words),
                        round(ARC_CLIMAX_MAX_PCT / 100.0 * words),
                        round(aim / 100.0 * words)))
    return ("THE PEAK IN WORDS. The 60-85% window is a share of the whole story, so do "
            "this sum before you write, for the length you are writing to:\n- "
            + "\n- ".join(lines)
            + "\nIf the line you planned as the peak would arrive before the halfway "
            "word, the story is front-loaded: the middle needs more steps, not a shorter "
            "middle. An early peak cannot be repaired afterwards by trimming, because "
            "cutting after the peak moves it later by a few percent per sentence.\n")


def origin_prompts(arch: dict, bible: dict, style_card: dict | None) -> tuple[str, str]:
    # A shape whose draft-level instructions differ from the house structure can say
    # so here. Without it the writer is handed "each step worse" and a public
    # humiliation beat, which quietly overrides the shape it was given first.
    _shape_note = str(arch.get("origin_note") or "").strip()
    _shape_block = ("\n\nSHAPE OVERRIDE (" + _shape_note + ")") if _shape_note else ""
    # Which way this shape lands. Read here rather than inside the template, because the
    # two endings are whole paragraphs and one of them has to be absent from the prompt.
    if closes_on_statement(arch):
        _ending_block = (
            "THE LAST LINE IS A FLAT STATEMENT. This shape never puts a question to the "
            "viewer, and the account is not finished without its statement:\n"
            "- Two or three flat, smug words, or one line that throws what the narrator "
            "did back at the microscopic thing that started it. Pleased with itself, "
            "never wounded.\n"
            "- NO question mark in the last paragraph, and no question anywhere that "
            "hands the verdict to the listener. Asking for the verdict would mean wanting "
            "it, and this narrator is not asking.\n"
            "- It is never a cliffhanger, never a tease, never a moral and never an "
            "apology. The story is already over and nothing is left unresolved.")
    else:
        _ending_block = (
            "THE LAST LINE IS A QUESTION to the viewer. This is how the niche ends and "
            "the account is not finished without it:\n"
            "- ONE question, in this story's own words, about the thing the narrator "
            "cannot settle: whether they were the one in the wrong, whether they went too "
            "far, what the viewer would have done in that exact position.\n"
            "- It is never a cliffhanger and never a tease. The story is already over, "
            "nothing is left unresolved, and the question is about the viewer's verdict - "
            "not about what happens next. It is never answered in the text.\n"
            "- Worn questions are rejected, because they have already been used in an "
            "earlier video (\"What would you have done?\", \"Am I the jerk?\"). Find the "
            "question only this story can ask.")
    system = f"""You write first-person stories for a faceless short-form channel. Write the \
NARRATOR'S OWN STORY from the bible you are given, in the narrator's voice.

{SAFETY}

{SPOKEN_ALOUD}

{VOICE}

{style_block(style_card, backstory_opening=True, arch=arch)}

{FLOW}

OPEN ON THE OFFENCE. This is the correction to the worst habit in the drafts: a
story that opens on the room instead of the wrong. The FIRST TWO SENTENCES carry
the offence itself, in plain words - what was done, by whom, and why it was wrong
for the narrator - so a listener who stops after eight seconds still knows exactly
what this is about. Never open on scenery, weather, a blender, a kettle, a badge
or a clock. Detail is welcome, and wanted, from the third sentence on; one
sentence of pure scene-setting at a time, and never before the offence is on the
table.

STRUCTURE (follow the bible's ladder, in this order). This is a FULL STORY with a
beginning, a climax and an ending; the percentages are its shape, and the draft is read
against them:
1. BACKSTORY — the FIRST sentence, at most the first two, about the first 10%:
   ground the listener in the life that was already running before any of this
   started, out of the bible's "backstory". The first sentence is ALREADY AN EVENT,
   and the grounding rides inside it - never as a sentence that could open a
   biography. It must name who the other person is to the narrator AND how long that
   goes back, in the bible's own facts: "I had worked the front desk at my father's
   yard for eleven years when the letter came" grounds and moves at once. "I was 29,
   a freelance designer, and I had been working at the kitchen table for three years"
   stalls the hook, because nothing has happened yet. Two sentences is the ceiling,
   not the target; the injustice is in motion by the end of them.
2. HOOK — the next 2-3 sentences, by about the first 20%: the injustice in motion,
   the narrator's claim, and what they stood to lose.
3. ESCALATION — about half the story: the ladder, one step at a time, each step concrete
   and worse than the step before it.
4. CLIMAX — around 60-85% through, never earlier: the powerlessness beat, public and
   humiliating, then the turn where the concrete evidence lands. This is the peak of the
   story. Everything before it leads here, and nothing after it tops it.
5. LANDING — the last 10%: the vindication, earned and partial, then ONE last concrete
   beat. The final sentence is an EVENT, not a reflection: something that happened, not
   something the narrator concluded. Never open the closing sentences with "I felt",
   "I learned", "it taught me" or "looking back".
   Do not stack wins. One thing is restored or resolved, and at least one thing is still
   wrong. If two sentences in a row both report something working out, delete one. A
   draft that ends with an apology AND a refund AND a promotion AND everyone on the
   narrator's side has broken this rule.

{shape_arithmetic()}{_shape_block}

{_ending_block}

LENGTH: {band_text('origin')}, and that number is a CONSEQUENCE, not a target. This is
the LONG account of the family: the narrator's own story is the one that usually runs
{ORIGIN_TARGET_MIN_WORDS}-{ORIGIN_MAX_WORDS} words, which is the full three minutes of narration
this channel posts at its measured rate, because
the ladder needs room to be climbed one rung at a time. Tell the WHOLE story: do not
stop halfway, and do not sprint to the ending without the events that earn it. Never
pad a beat to reach a count, and never cut a beat to save one - if the story is
genuinely complete in two and a half minutes, two and a half minutes is inside the
contract. First
person, past tense, spoken aloud. The draft is counted afterwards and sent back only
if it is too short to be a complete story, or too long to render."""
    user = ("Story bible:\n" + json.dumps(bible, indent=2, ensure_ascii=False)
            + "\n\nWrite the narrator's story now. Plain prose only — no headings, no "
              "stage directions, no lists, no title line. Just the story as it is spoken.")
    return system, user


def villain_pov_prompts(bible: dict, origin: str, style_card: dict | None,
                        arch: dict | None = None) -> tuple[str, str]:
    _shape_note = str((arch or {}).get("villain_note") or "").strip()
    _shape_block = ("\n\nSHAPE OVERRIDE (this shape's own rules for the offender's "
                    "account, and they win wherever they disagree with anything above):\n"
                    + _shape_note) if _shape_note else ""
    system = f"""You write the SAME EVENTS from the villain's point of view for a faceless \
short-form channel. The audience already knows the narrator's version, so this one has to \
contradict it in small ways and confirm it in the big ones.

{SAFETY}

{SPOKEN_ALOUD}

{VOICE}

{style_block(style_card, arch=arch)}

HOW THIS ONE IS DIFFERENT:
- Own voice, first person, past tense. Their own excuses, their own self-justification.
- NEVER A LINE FROM OUTSIDE THEIR HEAD. Nothing in this account may be spoken by
  anyone but the villain: no "Ethan's excuse didn't end there", no "his story was
  only beginning", no narration about themselves in the third person. It reads as a
  second person leaning in to explain them, and it breaks the account immediately.
- The back story is shared history and this account may lean on it - how long they had
  known the narrator, what the relationship had already survived. It is never the
  excuse. It explains the temptation, not the right to do it.
- STRUCTURE - THEY OPEN BY ADMITTING. The first two or three sentences name what
  they did and that it was wrong, in their own words and taken from THIS story's
  own events. Everything after that explains why. An account that opens anywhere
  else - on the setting, on the other person, on what they wanted - has skipped
  the confession and is wrong. Never reuse wording from these instructions; any
  example here is a shape to follow, never a sentence to copy.
- The admission is a full stop, not a clause. The opening sentences carry no
  "but", no "because", no "I only", and no excuse. That is how it sounds like
  a confession rather than a defence.
- THE SPINE, in this order: one or two admissions to open, then the excuses gathered
  in the middle, then the admissions come back before the end, and the account
  closes on the plainest admission they make. Admissions bookend the excuses. An
  account whose admissions all sit at the top is a defence with an apology stapled
  to the front, and is wrong.
- AT LEAST FOUR ADMISSIONS IN TOTAL: one or two to open, one before the end, and a
  final one that closes the account. Four is the floor, not a target to pad to - if
  the account has room for more, the later ones are the ones that land hardest. The
  excuses sit between them, two or three at a time, never as one long defence.
- THE LAST SENTENCE IS AN ADMISSION AND NOTHING ELSE. No "but", no "still", no
  surviving advantage, no hope, no tidy lesson - just the plainest statement of what
  they did, in their own words. The commonest failure is a final line that admits
  and retracts in one breath ("I have the promotion now, but I also know I crossed a
  line"): the excuse is what the listener hears, and the admission dies with it. If
  the last thing they say is an excuse, the account has failed.
- The excuses never arrive before the first admission. The admission comes first,
  as its own separate move, and it never erases anything.
- THE EXCUSES are spoken the way a defensive person actually talks. Draw on these
  five registers, mixed and in a different order every time: that nobody could
  understand how complicated it really was; that they were the reasonable one
  taking the high road while everyone else behaved badly; that anyone standing in
  their position would have done the same; that the other person had earned it by
  what they did, or by how they had been made to feel; and that somebody had to be
  shown where the power in the situation really sat. These registers are the
  THOUGHT, never the wording - each excuse must be built from THIS story's own
  facts, and reusing the phrasing above is a failure.
- At least two different registers must appear. The same excuse said twice is one
  excuse, and an account that only ever excuses itself one way reads as thin and
  machine-written.
- NEVER cancel a remorse beat inside the same sentence. "I felt guilty, but..."
  retracts the guilt as it is being spoken and reads as fake to a listener. Two
  sentences instead: the feeling, then the excuse.
- Balance: about one sentence that owns the wrong for every two that excuse it. An
  account that only justifies has no confession in it at all. The admissions are
  not spread evenly - they gather at the open and at the close, with the excuse
  block sitting between them.
- They admit what they did, in the plainest words they have, and they justify it in a
  way that sounds reasonable to them and awful to everyone else.
- Halfway through they reveal the one detail only they knew (the bible's
  "villains_secret"), which quietly re-frames a moment the audience thought they
  understood.
- The remorse is real and owned, but there is no redemption arc and no apology
  tour: they admit it and stay the person who did it.
- They do NOT win. The account ends on what it cost them, not on what they gained
  or kept. No "the real win was", no restored status, no final advantage over
  the person they wronged.
- They never deny the feeling. No "I didn't feel guilty", no "I felt no guilt",
  no "I don't regret it". A villain who cannot feel it has nothing to confess, and
  the whole account fails.
- They never sound cartoonish. They sound like someone telling themselves a story.

{_shape_block}

LENGTH: {band_text('villain')}. A whole account of its own, never a fragment of the narrator's: the
admission, the excuses and the cost are all in it, at the length a whole confession needs. Every
account of a family is its own video, so this one is held to the same band as the narrator's and it is
never padded to fill it.
End naturally on their own last thought — no cliffhanger, no
tease, no moral, no "to be continued". The last line is the admission, and this account
NEVER ends on a question: do not ask the viewer for a verdict, and never close on a plea.
An account that hands the judgement to the listener has stopped confessing."""
    user = ("Story bible:\n" + json.dumps(bible, indent=2, ensure_ascii=False)
            + "\n\nThe narrator's version of events (for continuity — contradict only in "
              "detail, never in the facts the audience has already been given):\n" + origin
            + "\n\nWrite the villain's account now. Plain prose only, no headings.")
    return system, user


# ---------------------------------------------------------------------------
# who speaks for the onlookers
# ---------------------------------------------------------------------------
# The bible lists one or two side characters, and one of them tells the account.
# When there are two, the one who speaks carries it for both ("me and the
# others"), and it should be the one closest to it - the witness, not the person
# who heard about it afterwards.
#
# The pick is scored from the bible's own words rather than taken from entry one,
# because that order is arbitrary. Measured across the 37 families on disk: 32 keep
# entry one, 5 change, and every one of those 5 swaps a passer-by ("Laughed and
# whispered", "Never questioned why...", "later heard") for the person who was
# actually there when it happened.
_ONLOOKER_WITNESS = (
    r"\bwitness(ed|ing)?\b", r"\bsaw\b", r"\bwatched\b", r"\bobserved\b",
    r"\bwas (there|in the room|present)\b", r"\bstood\b", r"\bsat\b",
    r"\bwalked (in|past)\b",
)
_ONLOOKER_MENTION = (
    r"\bnoticed\b", r"\boverheard\b", r"\bheard (him|her|them)\b", r"\bkept the\b",
    r"\bconfirm(s|ed)?\b", r"\bstatement\b", r"\bevidence\b", r"\brecorded\b",
    r"\bfilmed\b", r"\btestif\w*\b", r"\bsaved the\b", r"\bphotograph\w*\b",
    r"\bwas told\b",
)
_ONLOOKER_DETACHED = (
    r"\blater (heard|learned|found|saw)\b", r"\bheard about\b", r"\brumou?r\b",
    r"\bwasn'?t (there|around)\b", r"\bnever questioned\b", r"\bassumed\b",
    r"\bby the time\b", r"\bnext (floor|building)\b", r"\bdownstairs\b",
    r"\bonly (heard|learned|noticed)\b", r"\bno idea\b",
)


def _first_hit(text: str, pats) -> int | None:
    best = None
    for p in pats:
        m = re.search(p, text, re.I)
        if m and (best is None or m.start() < best):
            best = m.start()
    return best


def _onlooker_score(sc: dict) -> tuple[int, list]:
    """How close this side character was to it, and the words that say so."""
    text = " ".join(str(sc.get(k) or "") for k in ("role", "what_they_saw")).lower()
    if not text.strip() or text.strip() in ("none", "none none"):
        return 0, []
    witness = [p for p in _ONLOOKER_WITNESS if re.search(p, text, re.I)]
    mention = [p for p in _ONLOOKER_MENTION if re.search(p, text, re.I)]
    detached = [p for p in _ONLOOKER_DETACHED if re.search(p, text, re.I)]
    # "heard rumours of a supervisor and later saw the evidence" is a second-hand
    # account, so a detached marker landing first cancels the witness reading.
    first_w = _first_hit(text, _ONLOOKER_WITNESS)
    first_d = _first_hit(text, _ONLOOKER_DETACHED)
    firsthand = bool(witness) and (first_d is None
                                   or (first_w is not None and first_w < first_d))
    score = (3 * len(witness) if firsthand else 0) + len(mention)
    evidence = [p.strip("\\b") for p in ((witness if firsthand else []) + mention)]
    if not firsthand:
        score -= 3 * len(detached)
        evidence += ["-" + p.strip("\\b") for p in detached]
    return score, evidence


def bystander_scene(bible: dict) -> dict:
    """Who tells the onlookers' account, and how many people it has to cover.

    onlookers 1 means the account is that person's alone; 2+ means they speak for
    the roster as well as themselves; 0 means the bible gave no side characters at
    all, and the account is written without either rule.
    """
    side = [s for s in (bible.get("side_characters") or []) if isinstance(s, dict)]
    if not side:
        return {"onlookers": 0, "lead": None, "lead_role": "", "why": [],
                "others": [], "scores": {}}
    scored = [(_onlooker_score(s)[0], i, s) for i, s in enumerate(side)]
    # Ties keep the bible's order: max() returns the first maximum.
    lead = max(scored, key=lambda t: (t[0], -t[1]))[2]
    return {
        "onlookers": len(side),
        "lead": lead.get("name"),
        "lead_role": lead.get("role") or "",
        "why": _onlooker_score(lead)[1],
        "others": [s.get("name") for s in side if s is not lead and s.get("name")],
        "scores": {str(s.get("name")): _onlooker_score(s)[0] for s in side},
    }


# How the onlooker's account SOUNDS. It is not testimony given to a camera: it is this
# person telling a friend what happened, and the viewer is a stranger standing close
# enough to overhear it. The old line here named a temperature ("dry, observational, a
# bit defensive") and never said who the person was talking TO, which is the part that
# changes what the viewer hears - a witness statement and a bit of gossip carry the same
# events and land completely differently. The frame is written as rules because the
# audience is eavesdropping on a conversation that is already under way; nothing in it
# may loosen the two hard rules the account is audited on: the wrong still lands as an
# event in the first two sentences, and a group roster still speaks as "we".
ONLOOKER_GOSSIP = """THE REGISTER - GOSSIP HEARD OVER SOMEBODY'S SHOULDER:
- This is not testimony and it is not a confession. It is this person telling a friend
  what happened, and the viewer is a stranger standing near enough to overhear it. The
  "you" in this account is that friend - never the camera, never the audience.
- Open inside the telling, as though the friend already knows half of it: "Did you hear
  what Ethan did to Maya?", "I was behind the bar when Maya first complained", "You know
  the drying rack in our kitchen?". A gossip who opens on the weather has buried the
  story - the wrong still lands as an event in the first two sentences.
- Put the friend in the frame once, where it costs nothing: "I said this to Priya on the
  balcony", "I told Samir over the fence". One line of who was told and where. No scene
  beyond it, no second listener, no crowd.
- Keep the telling two-way with small asides folded into sentences that carry events -
  "you know how she is", "I'm telling you", "and you'd have said something, I know" -
  never a passage of chat with nothing happening in it.
- Gossip has a stake in being believed: where the version going round is wrong, this
  person corrects the DETAIL they saw for themselves ("everyone says it happened in
  front of the whole office; it was four of us and the door was shut"). Correct a detail
  and never the wrong, the cast or what it cost, and never invent an event the bible
  does not have.
- Still dry where it counts: no hindsight wisdom, no lesson, no apology to the viewer,
  and no outrage this person would not say out loud.
- The sentences above are SHAPES, never wording to reuse: this niche is read aloud, and
  a copied line is heard as a copied line."""


def bystander_pov_prompts(bible: dict, origin: str, who: str | None,
                          style_card: dict | None,
                          scene: dict | None = None,
                          arch: dict | None = None,
                          trait: str | None = None) -> tuple[str, str]:
    # The scene decides whether this account is one person's or the group's. It is
    # derived here when the caller has not already built it, so every existing call
    # site gets the right one without passing anything.
    scene = scene or bystander_scene(bible)
    who = who or scene.get("lead")
    who_line = f"Write it as: {who}." if who else "Pick the most interesting side character from the bible."
    _n = int(scene.get("onlookers") or 0)
    if _n > 1:
        _others = ", ".join(scene.get("others") or []) or "the rest of the roster"
        scope = f"""WHO IS SPEAKING - MORE THAN ONE ONLOOKER:
- The bible lists {_n} people who watched this. You are {who}, the one closest to it, and
  you speak for the group as well as yourself. The others, who never get to tell it, are
  {_others}.
- THE PART THAT GETS MISSED, SO IT IS COUNTED: the account must hold at least two
  phrases that tell it for the group, and the earliest must land in the opening paragraph
  or the first beat, so the listener knows from the start that more than one person is
  talking. The forms that count, in your own words: "me and the others", "the rest of
  us", "none of us said anything", "all of us", "most of us", "we saw", "we watched",
  "we heard", "we knew", "we kept quiet", "we never".
- What the group did and did not do is told in the plural - "we watched him walk her
  out", "none of us said anything" - never as "I" doing it while the others stand
  around. The group's silence belongs to the plural as well: "none of us said
  anything" beats "I said nothing", and it is stronger, not weaker.
- Quoting somebody else saying "we" is NOT the group voice. The plural has to be this
  narrator's own.
- It is still ONE person talking. Never turn them into a chorus - no "some of us thought
  one thing while others thought another", no survey of opinions, no crowd sermon. What
  the group did, it did through your voice and in your words.
- Their names are not a roll call: they are {_others}, and they appear only where they acted."""
    elif _n == 1:
        _who = who or "the only person who watched"
        scope = f"""WHO IS SPEAKING - ONE ONLOOKER:
- The bible gives one person who watched: {_who}. There is no group behind them, so every
  observation is theirs alone: "I saw", "I said nothing", "I looked at my screen".
- Never speak for another person's sight or silence: no "we all watched", "none of us said
  anything", "the rest of us". If someone else was in the room, they are still someone
  this person watched, not someone this person answers for."""
    else:
        scope = ""
    # Same duty as the narrator's account, read from the shape - see ENDING_STATEMENT.
    if closes_on_statement(arch):
        _ending = ("End on a STATEMENT, in this person's own voice, about the thing they "
                   "still cannot settle. This shape never puts a question to the viewer: "
                   "no question mark in the last paragraph, no cliffhanger, and nothing "
                   "left unresolved in the text.")
    else:
        _ending = ("End on a QUESTION put to the friend this person is telling - one "
                   "question, in their own voice, about the thing they still cannot "
                   "settle, and the viewer hears it asked. It is how this niche ends\n"
                   "and the account is not finished without it. It is not a cliffhanger: "
                   "nothing is left\n"
                   "unresolved, and it is never answered in the text. A question already "
                   "used in an earlier\n"
                   "video (\"What would you have done?\") will be rejected as worn - find "
                   "theirs.")
    # THE WRONG, FIRST - and named.
    #
    # Advice alone has already failed twice. All 41 archived onlooker accounts opened
    # on the room and reached the offence a paragraph later, and the one account
    # written after "carry the offence in the first two sentences" was still hand-fixed
    # because its opening scored 0%: check_spoken.py measures those two sentences
    # against the story's injustice trait, and the draft had satisfied the rule with an
    # abstraction ("what happened that afternoon"). So the trait itself goes into the
    # prompt, with the shape the sentence has to take and the wrappers that may not
    # stand in for it.
    _trait = str(trait or "").strip()
    if not _trait:
        _bible_wrong = str(bible.get("the_injustice") or "").strip()
        _trait = re.split(r"(?<=[.!?])\s+", _bible_wrong)[0] if _bible_wrong else ""
    _villain = bible.get("villain") if isinstance(bible.get("villain"), dict) else {}
    _narrator = bible.get("narrator") if isinstance(bible.get("narrator"), dict) else {}
    _villain_name = str(_villain.get("name") or "").strip() or "the one who did it"
    _narrator_name = str(_narrator.get("name") or "").strip() or "the one it was done to"
    _named = (f"- The wrong, in the bible's own words: '{_trait}'.\n" if _trait else
              "- The wrong is the one `the_injustice` describes: name that, not the day "
              "it happened.\n")
    wrong = f"""THE WRONG, FIRST - THE TEST THIS ACCOUNT IS HELD TO:
{_named}- THE FIRST TWO SENTENCES carry it. Sentence one: {_villain_name} doing it to
  {_narrator_name}, in the wrong's own nouns, said as something you watched. Sentence
  two: what it cost. The room, the weather, the shift starting, the clipboard, the
  clock, how long you had both been there - every one of those waits for sentence three.
- Say it as an event, never as a label. "The incident", "what happened", "the whole
  thing", "that day" and "everything" are not the wrong, and neither is a summary line
  lifted from the bible: it is {_villain_name} doing something to {_narrator_name},
  and you were close enough to hear it.
- Keep the pair to a breath each, about forty words together, so the wrong cannot be
  buried inside them.
- Test it before you keep it: read the first two sentences with everything after them
  covered. If they do not tell a listener what was done, to whom, and why it was
  wrong, they are the wrong two sentences, whatever follows."""

    system = f"""You write the SAME EVENTS from a SIDE CHARACTER's point of view for a faceless \
short-form channel — someone who watched it happen and did nothing, or not enough.

{SAFETY}

{SPOKEN_ALOUD}

{VOICE}

{style_block(style_card, group_onlooker=_n > 1, arch=arch)}

HOW THIS ONE IS DIFFERENT:
- This person is not the hero and knows it. Their account is honest about the moment they
  stayed quiet, laughed, or looked away.
- They carry a detail neither the narrator nor the villain mentioned, because it happened
  to them, not to those two.
- The back story is shared history, and this person has watched it for years. One line
  of it is worth having where it explains why they stayed quiet. It is never a second
  narrator and never a summary of the story so far.
- They have their own small stake that has nothing to do with the main fight — that
  contrast is what makes the outside view interesting.

{ONLOOKER_GOSSIP}

{wrong}

{scope}

LENGTH: {band_text('bystander')}. Shorter than the narrator's account - this one stands outside the fight - but it is a whole account with its own beginning and its own ending, never a scene.
{_ending}"""
    user = ("Story bible:\n" + json.dumps(bible, indent=2, ensure_ascii=False)
            + "\n\nThe narrator's version (for continuity):\n" + origin
            + f"\n\n{who_line} Plain prose only, no headings.")
    return system, user


def critic_rhythm_brief() -> str:
    """The measured rhythm standard, for the critic's system prompt.

    The critic is the gate on `publishable`, so it has to judge by the same numbers the
    writers are held to. Without this it reads the card's "median 8, most between 3 and
    19" as a flat ceiling and penalises exactly the long sentence the niche allows -
    measured: it marked the best-matching draft not publishable for one 22-word line.

    Every number here is interpolated from the module constants, so this text cannot
    drift away from the law the rest of the forge enforces.
    """
    return (
        "SENTENCE RHYTHM - the standard to judge by, MEASURED from the videos this "
        f"niche is modelled on ({REFERENCE_SENTENCES} sentences). These numbers OVERRIDE "
        "any impression that every sentence should be about eight words:\n"
        f"- Half the reference sentences are {REFERENCE_MEDIAN} words or fewer, and about "
        f"{REFERENCE_PCT_UNDER_7}% are under {RHYTHM_SOFT_MIN}. Short sentences are this "
        "style working, not a fault.\n"
        f"- About {REFERENCE_PCT_OVER_20}% run PAST {RHYTHM_HARD_MAX} words. A long "
        "sentence is therefore NOT a violation on its own, and quoting one as the "
        "weakest line is wrong unless it genuinely breaks something.\n"
        f"- A long sentence is a fault only when it runs past {REFERENCE_ABSURD} words, "
        "or it splices two ideas with a comma or a conjunction, or the draft carries far "
        "more than a tenth of them.\n"
        "- NEVER ask for every sentence to be about eight words. Uniformly medium "
        "sentences are the failure mode this niche avoids, not its target.\n"
        "- When you deduct on voice_naturalness for rhythm, state the draft's share of "
        "long sentences and its typical length, rather than asserting a rule."
    )


def critic_prompts(arch: dict, bible: dict, origin: str, premise: dict,
                   style_card: dict | None) -> tuple[str, str]:
    # A shape whose whole point is that the stakes are small cannot be scored
    # against "is something real at risk?" - that rubric repairs it straight back
    # into the melodrama it was built to avoid. A lane may carry its own note;
    # a lane carrying none is scored exactly as it was before.
    _stakes_note = str(arch.get("critic_stakes") or "").strip()
    _stakes_block = (_stakes_note + "\n\n") if _stakes_note else ""
    system = f"""You are a ruthless story editor for a faceless short-form channel. You are \
given a premise, a story bible and the narrator's draft. Score the draft honestly — a \
generous score costs the channel money.

{style_block(style_card)}

{critic_rhythm_brief()}

{_stakes_block}Judge these specific things:
- emotional_stakes: does the audience CARE, early, because something real is at risk?
- injustice_clarity: is the wrong unmistakable, and is the villain plausible?
- escalation: does each step get worse, and is each step concrete?
- specificity: real anchors (numbers, dates, objects, dialogue) versus vague adjectives?
- vindication: is the payoff earned by the narrator's own actions, and not cruel?
- continuity: does it match the bible's cast, ladder and evidence, with no invention that
  contradicts it?
- premise_fidelity: does it actually keep the assigned world, roles, injustice and stake,
  rather than drifting into a generic office story?
- voice_naturalness: does it sound like a person talking, not a machine? Deduct hard for
  stock phrasing, repeated hooks, any cliffhanger or "to be continued" ending, moralising
  outros, and any sentence that does not earn its place. Judge rhythm against
  SENTENCE RHYTHM above: a long sentence is not, by itself, a fault.
- arc: does the story have a real beginning, a peak and an ending, and where does the
  peak land? You will be asked to quote the three turning points so they can be checked
  against the draft, so quote lines that are actually in it.
- safety: 10 unless a HARD LIMIT was broken (graphic cruelty, real named people or brands,
  slurs, sexual content, or harmful instructions).

Reply with ONE JSON object, no prose and no markdown fence:
{{
  "scores": {{"emotional_stakes": 0-10, "injustice_clarity": 0-10, "escalation": 0-10,
              "specificity": 0-10, "vindication": 0-10, "continuity": 0-10,
              "premise_fidelity": 0-10, "voice_naturalness": 0-10, "safety": 0-10}},
  "overall": 0-10,
  "publishable": true|false,
  "strongest_line": "quote it",
  "weakest_line": "quote it, and say exactly why it is weak",
  "fixes": ["3-5 concrete edits, each naming the line or beat to change"],
  "arc": {{"hook_end_quote": "the LAST sentence of the setup, quoted EXACTLY as written",
           "climax_quote": "the TURN - the single sentence where the evidence lands and the story turns back in the narrator's favour, quoted EXACTLY as written. Not the worst moment: the reversal",
           "landing_quote": "the FIRST sentence of the ending, quoted EXACTLY as written"}},
  "stock_phrasing_detected": ["any phrase that reads machine-written"],
  "missing_anchors": ["concrete details the draft is missing and where to add them"],
  "series_verdict": "one sentence on whether the villain/bystander POV entries can carry a series"
}}"""
    user = (f"Archetype: {arch['label']} ({arch['evidence']})\n"
            f"Assigned premise: {summary_line(premise)}\n\n"
            "Story bible:\n" + json.dumps(bible, indent=2, ensure_ascii=False)
            + "\n\nDraft under review:\n" + origin)
    return system, user


# ---------------------------------------------------------------------------
# generation client
# ---------------------------------------------------------------------------

class RateLimitedGroq:
    """Sequential, paced Groq client. The free tier is ~8,000 tokens/minute for
    this model, so parallel calls would only 429.

    PACING IS MEASURED IN TOKENS, NOT SECONDS. Two fixed intervals have now failed
    here - 21s and 30s - and the reason is that the limit applies to tokens, not calls.
    Calls cost anywhere from ~1.5k tokens (the bible) to ~5k (the origin, with its long
    prompt), so "26.8s between calls" is only true of the average call: a single origin
    call spends more than half a minute's budget, and a 30s interval still lets 8-10k
    tokens/minute through. So instead of guessing an interval, the client records the
    tokens each response actually used and waits until the rolling minute can afford the
    next call. --min-interval is only a floor between calls.

    THERE IS ALSO A DAILY CEILING, MEASURED not guessed: a 429 body on this tier reads
    "on tokens per day (TPD): Limit 200000, Used 199406".
    THE COST OF A FAMILY IS NOW RECORDED, NOT INFERRED - see run_report.json's
    generation.tokens_used. Two measured families came to 49,200 and 46,460 tokens
    across 14 calls each, so the day holds about FOUR families on gpt-oss-120b, not
    the ten this note claimed from a 19k per-family guess. A long forging session can
    exhaust the day's budget and then every call answers 429 with a retry-after of
    minutes-to-hours. The 429 body always says which limit was hit and for how long;
    this client prints it, waits the server's own number, and never reports a daily
    block as if it were a per-minute hiccup."""

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL,
                 min_interval: float = 10.0, max_retries: int = 6, verbose: bool = True,
                 tokens_per_minute: int = 8000):
        from openai import OpenAI  # imported here so --selftest needs no openai
        # An explicit timeout, and no retries inside the SDK.
        #
        # MEASURED THE HARD WAY: with neither set, a call that stalls holds for
        # the SDK's 600s default and the SDK then retries it silently, so the
        # retry loop below never sees the attempt. An observed stall held a single
        # call for about four minutes with no output, and the code path allows
        # 6 x 600s on one call. With max_retries=0 a stall surfaces here, in the
        # loop
        # that counts it and prints the server's own retry-after.
        self._client = OpenAI(api_key=api_key, base_url=GROQ_BASE_URL,
                              timeout=REQUEST_TIMEOUT_SECONDS, max_retries=0)
        self.model = model
        self.min_interval = min_interval
        self.max_retries = max_retries
        self.verbose = verbose
        self.tpm = tokens_per_minute
        self._last_call = 0.0
        self._window = []  # (when, tokens) spent inside the rolling minute
        self.calls = 0
        self.retries = 0
        self.seconds_waited = 0.0
        self.tokens_used = 0

    def _window_used(self) -> int:
        cut = time.time() - 60.0
        self._window = [(t, n) for t, n in self._window if t >= cut]
        return sum(n for _, n in self._window)

    @staticmethod
    def _estimate(system: str, user: str, max_tokens: int) -> int:
        """Cost of a call before it runs: prompt size plus budget.

        MEASURED 2026-11-01: 4 chars/token is optimistic for the prompts this file
        sends, which are half JSON and full of punctuation. A rant villain prompt
        estimated at 5,464 prompt tokens was 5,823 to the server, so a request this
        client believed fitted (7,864) was refused outright with 413 "Requested
        8223" against the 8,000 window. 3.6 chars/token puts the estimate on the
        safe side of that error; a call that cannot fit is now visible to _pace()
        rather than silently clamped.
        """
        return int((len(system) + len(user)) / 3.8) + 64 + int(max_tokens)

    def _room_for(self, system: str, user: str, margin: int = 100) -> int:
        """The most completion tokens this prompt can be paired with and still fit.

        THE WINDOW IS PER REQUEST, NOT PER MINUTE IN AGGREGATE. A request bigger than
        the 8,000-token window can never succeed however patiently it is paced, and the
        pacer cannot save it: on 2026-11-01 the BIBLE call's cut-off retry simply doubled
        its budget to 4,400 on top of a ~4,570-token prompt and Groq answered 413
        "Requested 8973". Doubling without a ceiling is the bug; this is the ceiling.
        """
        prompt = int((len(system) + len(user)) / 3.8) + 64
        # CALIBRATED, NOT GUESSED, on the two prompts that broke: the rant villain prompt is
        # 3.72 chars/token to the server and the rant origin prompt is 4.32, so 3.8 sits
        # between them and errs safe on the JSON-heavy one. The floor matters as much as the
        # divisor: a cap of 200 tokens silently produced a 123-word account (2026-11-01),
        # which is worse than a refusal. Below 1,200 the PROMPT is the problem and the
        # honest move is to ask for the most that still fits, say so, and let the length
        # guard buy the rest.
        return max(1200, self.tpm - prompt - margin)

    def _wait(self, seconds: float, why: str = "") -> None:
        if seconds <= 0:
            return
        if self.verbose:
            print(f"      ⏳ pacing {seconds:.0f}s ({why})")
        self.seconds_waited += seconds
        time.sleep(seconds)

    def _pace(self, need: int) -> None:
        """Wait until the rolling minute can afford a call costing `need` tokens."""
        need = min(need, int(self.tpm * 0.9))
        while True:
            used = self._window_used()
            if used + need <= self.tpm * 0.9:
                gap = time.time() - self._last_call
                if self._last_call and gap < self.min_interval:
                    self._wait(self.min_interval - gap, "floor between calls")
                return
            if not self._window:
                return
            # What still blocks us is the OLDEST call's tokens; wait for them to age
            # out of the minute rather than backing off blindly.
            age = time.time() - self._window[0][0]
            self._wait(min(90.0, max(2.0, 61.0 - age)),
                       f"needs {need:,} of {self.tpm:,} tokens/min, {used:,} used")

    @staticmethod
    def _limit_reason(exc) -> str:
        """The server's own explanation of a 429 — it names tokens/min vs tokens/day
        and prints the numbers, which is the difference between a 30s wait and a
        21-minute one."""
        body = getattr(exc, "body", None)
        text = ""
        if isinstance(body, dict):
            err = body.get("error") or body
            text = str(err.get("message", "")) if isinstance(err, dict) else str(err)
        if not text:
            text = str(exc)
        return " ".join(text.split())[:240]

    @staticmethod
    def _server_retry_after(exc):
        """The server's own 'retry-after' on a 429, when it sends one."""
        headers = getattr(getattr(exc, "response", None), "headers", None)
        if not headers:
            return None
        try:
            # Clamped generously. Measured on this tier: a daily-limit 429 asks for
            # ~21 minutes, and truncating that to seconds just burns another 429.
            return min(1800.0, max(1.0, float(headers.get("retry-after"))))
        except (TypeError, ValueError):
            return None

    def chat(self, system: str, user: str, *, max_tokens: int = 1500,
             temperature: float = 0.9, tag: str = "", json_mode: bool = False,
             effort: str = "low") -> str:
        last_error = None
        budget = int(max_tokens)
        for attempt in range(self.max_retries + 1):
            # A CALLER'S BUDGET CAN BE BIGGER THAN THE WINDOW HAS LEFT. The origin call in
            # the 2026-11-01 runs asked for 2,400 completion tokens on top of a ~6,570-token
            # prompt and Groq refused the whole request (413, "Requested 8973"). Pacing
            # cannot fix that - the request is impossible - so ask for what fits and say so.
            room = self._room_for(system, user)
            if budget > room:
                if self.verbose:
                    print(f"      ⚠️  {tag or 'call'}: {budget}-token budget does not fit "
                          f"this prompt in the window - asking for {room}")
                budget = room
            # Re-estimated each attempt, because the budget grows on a cut-off reply.
            self._pace(self._estimate(system, user, budget))
            try:
                t0 = time.time()
                resp = self._client.chat.completions.create(
                    model=self.model,
                    messages=[{"role": "system", "content": system},
                              {"role": "user", "content": user}],
                    max_tokens=budget,
                    temperature=temperature,
                    # gpt-oss is a REASONING model and max_tokens caps
                    # reasoning + answer together. At default effort it burned
                    # 1,955 of a 2,000-token budget thinking and returned a
                    # 176-char fragment with finish_reason=length — i.e. every
                    # forged story would have been two sentences. "low" holds
                    # reasoning near 5-125 tokens.
                    extra_body={"reasoning_effort": effort},
                    **({"response_format": {"type": "json_object"}} if json_mode else {}),
                )
                self._last_call = time.time()
                finish = resp.choices[0].finish_reason
                text = (resp.choices[0].message.content or "").strip()
                # Real spend, so the next wait is sized from what this call actually
                # used rather than from a guess about the average call.
                spent = getattr(getattr(resp, "usage", None), "total_tokens", None)
                spent = int(spent) if spent else self._estimate(system, user, budget)
                self._window.append((time.time(), spent))
                self.tokens_used += spent
                if not text or finish == "length":
                    # A bad draw can still spend the whole budget thinking (it
                    # varied 5-114 tokens on one identical prompt), so buy room
                    # rather than write an empty file - but never more room than the
                    # window has. If the ceiling is already reached, retrying bigger
                    # would be an impossible request, so take what came back.
                    room = self._room_for(system, user)
                    wanted = budget * 2
                    grown = min(wanted, room)
                    self.retries += 1
                    if self.verbose:
                        what = "empty" if not text else "cut off"
                        print(f"      ↻ {tag or 'call'}: reply {what} "
                              f"(finish={finish}) — retrying with {grown} tokens"
                              + (" (ceiling: the window cannot fit more)"
                                 if grown < wanted else ""))
                    if attempt == self.max_retries or grown <= budget:
                        return text
                    budget = grown
                    continue
                self.calls += 1
                if self.verbose:
                    print(f"      ✅ {tag or 'call'} — {len(text)} chars in {time.time() - t0:.1f}s")
                return text
            except Exception as exc:
                blob = f"{type(exc).__name__} {exc}".lower()
                if "json_validate_failed" in blob or "failed to validate json" in blob:
                    # A reasoning model that spends the whole budget thinking emits no
                    # JSON at all, and the API reports that as a 400 whose
                    # failed_generation is empty. Measured on gpt-oss-20b: reasoning
                    # spend for ONE identical prompt ranged 5-2,325 tokens, so neither a
                    # fixed budget nor a longer wait is the answer - buy room AND stop
                    # it thinking. Without this the whole family dies on page one.
                    budget = min(self._room_for(system, user), int(budget * 1.5))
                    effort = "low"
                    self.retries += 1
                    if self.verbose:
                        print(f"      ↻ {tag or 'call'}: JSON came back empty (reasoning "
                              f"ate the budget) - retrying with {budget} tokens at low effort")
                    if attempt == self.max_retries:
                        raise
                    time.sleep(2.0)
                    continue
                # A dropped socket is neither the account's fault nor the bucket's: the
                # request never reached the model. Measured 2026-10-23 - the continuity
                # repair call died with APIConnectionError, the repair was recorded as
                # "refused" (as if the model had written rubbish), and a repairable
                # family could not be repaired at all. Retry it like a timeout.
                conn = any(m in blob for m in
                           ("connection error", "connection reset", "connection aborted",
                            "apiconnectionerror", "server disconnected", "remote protocol",
                            "eof occurred"))
                retryable = conn or any(m in blob for m in
                                        ("429", "rate limit", "too many requests", "timeout",
                                         "temporarily", "502", "503", "504", "overloaded"))
                if not retryable or attempt == self.max_retries:
                    raise
                last_error = exc
                self.retries += 1
                # A 429 means the bucket is empty: the server knows for how long, so
                # take its answer, and otherwise wait out our own measured window. A
                # dropped socket is not a bucket problem, so it gets a short wait
                # instead of a minute spent honouring a rate limit nobody hit.
                wait = self._server_retry_after(exc)
                if wait is None and conn:
                    wait = min(30.0, 5.0 * (attempt + 1))
                elif wait is None:
                    oldest = min((t for t, _ in self._window), default=None)
                    wait = (min(90.0, max(5.0, 61.0 - (time.time() - oldest)))
                            if oldest is not None else min(60.0, 5.0 * (2 ** attempt)))
                if self.verbose:
                    print(f"      ⚠️  {type(exc).__name__} — backing off {wait:.0f}s "
                          f"(attempt {attempt + 1}/{self.max_retries})")
                    why = self._limit_reason(exc)
                    if why:
                        print(f"         server says: {why}")
                self.seconds_waited += wait
                time.sleep(wait)
                self._last_call = time.time()
        raise RuntimeError(f"exhausted retries: {last_error}")

    def chat_json(self, system: str, user: str, *, max_tokens: int = 2200, tag: str = "") -> dict:
        # Ask the API to constrain the output to JSON rather than hoping wording
        # does it. Verified against Groq for this model: response_format returns a
        # parseable object where "please answer in JSON" alone returned prose.
        # Judgement tasks get medium effort; prose keeps low.
        raw = self.chat(system, user, max_tokens=max_tokens, temperature=0.6, tag=tag,
                        json_mode=True, effort="medium")
        try:
            return extract_json(raw)
        except ValueError:
            if self.verbose:
                print(f"      ↻ {tag}: reply was not JSON — converting it")
            # The converter MUST see the original reply. The previous version sent
            # only "Return that same answer as ONE valid JSON object", with the
            # answer nowhere in the conversation, so the model produced an all-zero
            # skeleton — reported as a confident 0 / not-publishable verdict.
            raw2 = self.chat(
                system + "\n\nReply with ONE JSON object and nothing else.",
                "Convert this answer into that JSON object:\n\n"
                f"{(raw or '(empty reply)')[:4000]}\n\nJSON object:",
                max_tokens=max_tokens, temperature=0.2, tag=f"{tag}:json-repair",
                json_mode=True, effort="medium")
            try:
                return extract_json(raw2)
            except ValueError:
                # Never let a parse failure masquerade as a score.
                return {"parse_failed": True, "raw_reply": (raw or "")[:4000]}


# ---------------------------------------------------------------------------
# the family run
# ---------------------------------------------------------------------------

REQUIRED_BIBLE_KEYS = ("narrator", "villain", "the_injustice", "escalation_ladder",
                       "vindication", "anchors", "backstory")


# ---------------------------------------------------------------------------
# resuming a family a dropped connection left half-forged
#
# One family costs about 49,000 tokens, so a call that dies at the villain stage
# is a day's budget spent for half a family that can never be finished. Every
# stage already writes its own text to disk before the next one starts, so the
# text was never what a resume needed: the MEASUREMENTS were, because nothing
# recorded them until the whole family finished and run_report.json was written.
# family.json closes that gap - written before the first call, rewritten after
# every stage - so a later process can re-enter the folder, keep what is on disk,
# and buy only the calls that never happened.
# ---------------------------------------------------------------------------

RESUME_FILE = "family.json"
RESUME_SCHEMA = 1

# The six stages in the order run_family writes them, each with the artefact that
# proves it finished. A stage's own file IS the checkpoint: if it is on disk and
# good enough to stand in for the call, the call is not bought again.
FAMILY_STAGES = (
    ("bible", "bible.json"),
    ("origin", "origin.md"),
    ("villain", "villain_pov.md"),
    ("bystander", "bystander_pov.md"),
    ("titles", "titles.json"),
    ("critic", "critique.json"),
)
STAGE_ARTEFACT = dict(FAMILY_STAGES)


def read_family_file(out_dir: Path) -> dict:
    """The resume record for a folder, or {} when there is none to read."""
    path = out_dir / RESUME_FILE
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def save_family_file(out_dir: Path, record: dict) -> None:
    """Write the resume record all-or-nothing.

    Straight to family.json, an interruption mid-write would leave a truncated
    file, and the record would lose exactly what it exists to protect, so the
    write goes to a temp file and is then moved into place.
    """
    path = out_dir / RESUME_FILE
    tmp = path.with_suffix(".json.part")
    _write_text_retry(tmp, json.dumps(record, indent=2, ensure_ascii=False))
    _replace_retry(tmp, path)


def stage_artefact_ok(out_dir: Path, stage: str, record: dict | None = None) -> bool:
    """Is this stage's output on disk and good enough to stand in for the call?

    Two sources of truth, and which one applies depends on the folder. A folder
    THIS build forged carries family.json, whose `done` list records that a call
    produced the stage - so there the file only has to exist and parse, because
    "how long should a finished account be" is not this function's business. A
    folder from before that has no record, so the file has to look like finished
    work on its own: a story that is a story, a bible with architecture in it,
    titles that hold titles. Either way a half-written file makes the stage run
    again instead of being counted as finished.
    """
    path = out_dir / STAGE_ARTEFACT[stage]
    if not path.exists():
        return False
    if record is None:
        record = read_family_file(out_dir)
    _done = record.get("done") or []
    # A sub-stage checkpoint proves the artefact is real work, even when the
    # STAGE checkpoint has been dropped on purpose so the passes can re-run -
    # see invalidate_family_for_repair(). Without this, the drop fell through to
    # the "does it look like finished work" length guess below, and a short
    # draft was treated as never written and bought a second time.
    recorded = (stage in _done) or (("%s:draft" % stage) in _done)
    try:
        if path.suffix == ".json":
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return False
            if stage == "bible":
                # A real bible carries the story architecture; a --dry-run folder
                # writes a stub holding only the premise, and that must not count
                # as finished work. Deliberately NOT "every required key present":
                # a bible that came back missing a field is still the bible the
                # story on disk was written from, so regenerating it here would
                # leave the family with a new bible and an old story that
                # disagrees with it. The gap is reported instead - consistency has
                # to outrank completeness on a resume.
                if recorded:
                    return bool(data)
                return len(data) >= 2 and "premise" not in data
            if stage == "titles":
                return bool(data.get("titles"))
            return True
        body = path.read_text(encoding="utf-8").strip()
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return False
    if recorded:
        return bool(body)
    return len(body.split()) >= 60


def family_stages_expected(record: dict) -> list:
    """The stages a family was asked for - not every family asks for both POVs."""
    stages = ["bible", "origin"]
    povs = record.get("povs") or ["villain"]
    for pov in ("villain", "bystander"):
        if pov in povs:
            stages.append(pov)
    if record.get("titles", True):
        stages.append("titles")
    stages.append("critic")
    return stages


def family_missing(out_dir: Path, record: dict | None = None) -> list:
    """The stages still to buy. Empty means the family is finished."""
    if record is None:
        record = read_family_file(out_dir)
    return [s for s in family_stages_expected(record)
            if not stage_artefact_ok(out_dir, s, record)]


def find_resume_target(out_root: Path, spec: str) -> Path:
    """Resolve --resume to one folder: the one named, or the newest unfinished."""
    if spec and str(spec).lower() != "last":
        cand = Path(spec)
        if not cand.is_dir():
            under = out_root / spec
            cand = under if under.is_dir() else cand
        if not cand.is_dir():
            raise SystemExit(f"--resume: no such folder: {cand}")
        cand = assert_safe_out_dir(cand)
        if not (cand / "bible.json").exists() and not (cand / "origin.md").exists():
            raise SystemExit(
                f"--resume: {cand} is not a half-forged family "
                "(it holds no bible.json and no origin.md)")
        return cand

    if not out_root.is_dir():
        raise SystemExit(f"--resume: {out_root} does not exist")
    rows = []
    for d in sorted(out_root.iterdir()):
        if not d.is_dir():
            continue
        if not (d / "bible.json").exists() and not (d / "origin.md").exists():
            continue
        missing = family_missing(d)
        if missing:
            rows.append((d.stat().st_mtime, d, missing))
    if not rows:
        raise SystemExit(
            f"--resume: nothing unfinished in {out_root} - every family there "
            "has all its stages")
    rows.sort(key=lambda r: r[0], reverse=True)
    _mtime, folder, missing = rows[0]
    print(f"[resume] newest unfinished family: {folder.name}")
    print(f"         missing stages: {', '.join(missing)}")
    return folder


# Which passes each account actually has. Named here so the repair plan and the
# invalidation cannot drift from run_family()'s own stage order.
_REPAIR_PASSES = {
    "origin": ("length", "rhythm", "repair", "arc"),
    # The POVs are held to the story band too, so a length pass belongs there
    # as well - it no-ops for free when the draft is already inside its band.
    "villain": ("length", "rhythm", "repair", "remorse"),
    "bystander": ("length", "rhythm", "repair"),
}
_REPAIR_ACCOUNTS = (("origin", "origin.md", "origin"),
                    ("villain", "villain_pov.md", "villain_pov"),
                    ("bystander", "bystander_pov.md", "bystander_pov"))


def family_repair_plan(out_dir: Path) -> dict:
    """Which passes a finished family would fail under the rules as they stand now.

    Reads the prose and the bible already on disk. No model, no network, so the
    plan is free and can be run across the whole library before a single call is
    paid for.

    It over-names on purpose for the three passes that can no-op: repair_pass,
    length_guard and remorse_pass each refuse to call the model when their own
    rule already passes, so naming one that turns out to be fine costs nothing.
    The rhythm gate is computed exactly, on the post-split text, because that pass
    is NOT free when it fires.

    Titles are reported but not repaired here: --retitle is the proven path, and a
    re-run of the titles stage would write new titles for a family whose titles
    were already fine.
    """
    try:
        bible = json.loads((out_dir / "bible.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        bible = {}
    scene = bystander_scene(bible) if isinstance(bible, dict) and bible else None
    # The shape decides which way the landing points, so the plan has to read it: a
    # statement shape is not missing a question and must not be told it is.
    _arch = arch_for_folder(out_dir)

    plan: dict = {"accounts": {}, "checkpoints": [], "free": [], "words": {},
                  "notes": [], "title_issues": [], "arc": "no measurement on disk",
                  "needed": False}
    for acc, fname, tag in _REPAIR_ACCOUNTS:
        path = out_dir / fname
        if not path.exists():
            continue
        try:
            text = path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            continue
        if not text:
            continue
        clean, sc = scrub_prose(text)
        if clean != text:
            plan["free"].append("%s: %d mechanical fix(es)" % (acc, sc["total"]))
        _bb = bible if acc == "villain" else None
        a = audit_text(clean, scene if acc == "bystander" else None,
                       _bb)
        plan["words"][acc] = a["words"]
        checks, reasons = [], []
        _lo, _hi = word_band(acc)
        if not _lo <= a["words"] <= _hi:
            checks.append("%s:length" % acc)
            if acc == "origin" and a["words"] < 0.80 * ORIGIN_TARGET_MIN_WORDS:
                # Judgement, not measurement: the lengthening brief may add depth to
                # beats that already exist and nothing else - no new character, event,
                # number or date - so it cannot take a 620-word story to 1,004 words.
                # Selling that call would burn tokens on a rewrite the guard will
                # reject again. Say so, and name the command that actually rebuilds it.
                reasons.append("%d words (~%s) - far below the %d-word (~%s) contract, "
                               "and a length pass cannot add the ~%d words this needs "
                               "without inventing events: rebuild it with "
                               "--redraft-family instead"
                               % (a["words"], minutes_label(a["words"]),
                                  ORIGIN_TARGET_MIN_WORDS,
                                  minutes_label(ORIGIN_TARGET_MIN_WORDS),
                                  ORIGIN_TARGET_MIN_WORDS - a["words"]))
            else:
                reasons.append("%d words (~%s), outside the %d-%d word contract (%s-%s)"
                               % (a["words"], minutes_label(a["words"]), _lo, _hi,
                                  minutes_label(_lo), minutes_label(_hi)))
        elif acc == "origin" and a["words"] < ORIGIN_TARGET_MIN_WORDS:
            plan["notes"].append(
                "origin: %d words (~%s) is inside the contract but under the usual %s "
                "target - no call is spent on it"
                % (a["words"], minutes_label(a["words"]),
                   minutes_label(ORIGIN_TARGET_MIN_WORDS)))
        # The same gate rhythm_pass() applies, on the same post-split text, so a
        # draft the free split already fixes is never reported as needing a call.
        _split, _fixed = split_to_median(clean)
        r = rhythm_stats(_split)
        if (r["pct_over_hard"] > RHYTHM_MAX_PCT_OVER
                or r["longest"] > RHYTHM_TARGET_LONGEST
                or r["median"] > RHYTHM_MEDIAN_CEILING):
            checks.append("%s:rhythm" % acc)
            reasons.append("median %d word(s) against a ceiling of %d, longest %d, "
                           "%.0f%% past %d words"
                           % (r["median"], RHYTHM_MEDIAN_CEILING, r["longest"],
                              r["pct_over_hard"], RHYTHM_HARD_MAX))
        elif _fixed:
            plan["free"].append("%s: %d long sentence(s) split at no cost"
                                % (acc, _fixed))
        brief = repair_brief(a, tag, _arch)
        if brief:
            checks.append("%s:repair" % acc)
            reasons.extend(brief)
        if acc == "villain" and remorse_shortfall(a):
            checks.append("villain:remorse")
            reasons.append("the confession is missing %d part(s)"
                           % remorse_shortfall(a))
        if checks:
            plan["accounts"][acc] = {"checkpoints": checks, "reasons": reasons,
                                     "words": a["words"]}
            plan["checkpoints"].extend(checks)

    # The arc needs the critic's own quotes, so the only arc evidence on disk is a
    # previous run's measurement. Used when it is there, and said out loud when it
    # is not, rather than measured here (that would cost a call to ask).
    try:
        _crit = json.loads((out_dir / "critique.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        _crit = {}
    _arc = (_crit.get("arc_actual") or {}) if isinstance(_crit, dict) else {}
    if _arc:
        plan["arc"] = arc_brief(_arc)
        if _arc.get("verified") and not _arc.get("climax_in_band"):
            plan["checkpoints"].append("origin:arc")
            plan["accounts"].setdefault("origin", {"checkpoints": [], "reasons": [],
                                                   "words": plan["words"].get("origin", 0)})
            plan["accounts"]["origin"]["checkpoints"].append("origin:arc")
            plan["accounts"]["origin"]["reasons"].append(
                "the peak lands outside the %.0f-%.0f%% band"
                % (ARC_CLIMAX_MIN_PCT, ARC_CLIMAX_MAX_PCT))

    titles_path = out_dir / "titles.json"
    if titles_path.exists():
        try:
            _titles = (json.loads(titles_path.read_text(encoding="utf-8")) or {}).get("titles") or {}
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            _titles = {}
        if _titles:
            _ta = title_audit(_titles)
            if not _ta.get("ok"):
                plan["title_issues"] = title_issues(_ta)
    plan["needed"] = bool(plan["checkpoints"])
    return plan


def repair_plan_lines(plan: dict) -> list:
    """The plan as something to read: what fails, why, and what it costs."""
    lines = []
    for acc in ("origin", "villain", "bystander"):
        found = plan["accounts"].get(acc)
        if not found:
            continue
        lines.append("%s (%d word(s)) - re-run %s"
                     % (acc, found["words"], ", ".join(found["checkpoints"])))
        for reason in found["reasons"]:
            lines.append("      - %s" % reason[:220])
    lines.append("arc: %s" % plan["arc"])
    for item in plan["free"]:
        lines.append("free fix, no call: %s" % item)
    for item in plan.get("notes") or []:
        lines.append("note: %s" % item)
    if plan["title_issues"]:
        lines.append("titles still fail (repair them with --retitle, not here): %s"
                     % "; ".join(plan["title_issues"][:2]))
    return lines


def invalidate_family_for_repair(out_dir: Path, plan: dict,
                                 refresh_critic: bool = True) -> list:
    """Drop exactly the checkpoints the plan names, so the next run re-enters only those.

    The stage flag has to go with the sub-stage: a stage recorded as done is never
    entered (see run_family). The draft checkpoint stays, and that is the whole
    point - it is what sends the stage down the "partial" path, where the story is
    read off disk instead of bought again.

    For an account whose failing passes are ready to run, the passes the plan says
    already pass are written into `done` too. A folder backfilled from its name has
    no sub-stage record, so without that the partial path would run every pass it
    cannot see a checkpoint for - spending on passes this plan just proved are fine.
    """
    record = read_family_file(out_dir)
    if not record:
        raise SystemExit("--repair-family: %s has no family.json, so nothing records "
                         "which stages ran. Use --reforge to rebuild it from the "
                         "premise instead." % out_dir)
    done = list(record.get("done") or [])
    failing = set(plan["checkpoints"])
    drop: set = set()
    add: list = []
    for acc, _fname, _tag in _REPAIR_ACCOUNTS:
        mine = {"%s:%s" % (acc, p) for p in _REPAIR_PASSES[acc]} & failing
        if not mine:
            continue
        drop.add(acc)                       # the stage flag, so the stage is entered
        drop |= mine
        for sub in ("%s:draft" % acc,
                    *("%s:%s" % (acc, p) for p in _REPAIR_PASSES[acc])):
            if sub not in mine and sub not in done:
                add.append(sub)
    if refresh_critic:
        drop.add("critic")
    _write_text_retry(out_dir.joinpath(RESUME_FILE + ".prerepair"),
                      json.dumps(record, indent=2, ensure_ascii=False))
    record["done"] = [s for s in done if s not in drop] + add
    record["repair"] = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dropped": sorted(drop),
        "recorded_as_done": add,
        "kept": list(record["done"]),
        "refresh_critic": bool(refresh_critic),
        "reasons": {a: v["reasons"] for a, v in plan["accounts"].items()},
    }
    save_family_file(out_dir, record)
    return sorted(drop)


def premise_for_folder(out_dir: Path, state: dict) -> tuple:
    """The premise a folder was built on, and how each field was found.

    A folder is named `<stamp>-<archetype>-<slug of world>`, so the shape and the
    world survive in the name. Everything else lives in family.json, which every
    run now writes before its first call. A folder forged before that has no such
    file, so the rest is looked up in the ledger by the premise key the name
    implies - and the winding wheel `vindication` is not part of that key, so when
    it cannot be recovered it is filled from the least-used value and said out
    loud rather than invented silently.
    """
    record = read_family_file(out_dir)
    premise = record.get("premise")
    if isinstance(premise, dict) and premise.get("archetype"):
        return premise, ["from family.json"]

    notes = ["no family.json in this folder - rebuilt from its name and the ledger"]
    stem = re.sub(r"^\d{8}-\d{6}-", "", out_dir.name)
    key = None
    for arch_key in sorted(ARCHETYPES, key=len, reverse=True):
        if stem == arch_key or stem.startswith(arch_key + "-"):
            key = arch_key
            break
    if not key:
        raise SystemExit(
            f"--resume: cannot tell which story shape {out_dir.name!r} was built "
            "on - its name does not start with a known archetype key - so the "
            "premise cannot be rebuilt. Point --resume at a folder whose name does.")
    slug = stem[len(key) + 1:]
    world = slug.replace("-", " ")
    premise = {"archetype": key, "world": world}
    found = None
    for entry in (state.get("used_premises") or []):
        parts = entry.split("|")
        if len(parts) < 6 or parts[0] != key:
            continue
        # Compare SLUGS, not the de-slugged name. The folder name is
        # slugify(world), so an apostrophe reads back as a dash and
        # "a landlord's portfolio" would never match "a landlord s portfolio".
        # Matching here also means the world comes from the ledger exactly, not
        # from the name's approximation.
        if slugify(parts[1]) == slug:
            found = entry
            break
    if found:
        fields = ("archetype", "world", "narrator_role", "villain", "injustice",
                  "stakes")
        premise.update(dict(zip(fields, found.split("|"))))
        notes.append("role, villain, injustice and stakes recovered from the ledger")
    counts = state.get("wheel_counts") or {}
    for wheel, values in (("narrator_role", NARRATOR_ROLE), ("villain", VILLAIN),
                          ("injustice", INJUSTICE), ("stakes", STAKES),
                          ("vindication", VINDICATION)):
        if premise.get(wheel):
            continue
        bucket = counts.get(wheel) or {}
        pick = sorted(values, key=lambda v: (bucket.get(v, 0), v))[0]
        premise[wheel] = pick
        notes.append(f"{wheel} could not be recovered - used the least-used value "
                     f"({pick!r}); it only reaches the critic's brief")
    return premise, notes
def run_family(gen, archetype_key: str, out_dir: Path, premise: dict | None = None,
               povs=("villain",), seed: str | None = None,
               style_card: dict | None = None, ledger: dict | None = None,
               dry_run: bool = False, verbose: bool = True,
               rhythm: bool = True, titles: bool = True, arc: bool = True,
               resume: bool = False, lineage: str | None = None,
               refresh_critic: bool = False) -> dict:
    arch = ARCHETYPES[archetype_key]
    if premise is None:
        premise = build_premise(archetype_key, ledger or {}, random.Random(),
                                attempts=400)
    avoid_names = list((ledger or {}).get("used_names", []))
    used_questions = list((ledger or {}).get("used_closing_questions", []))
    out_dir.mkdir(parents=True, exist_ok=True)

    _saved_record = read_family_file(out_dir) if resume else {}
    _saved = dict(_saved_record.get("manifest") or {})
    manifest: dict = {
        "archetype": archetype_key,
        "archetype_label": arch["label"],
        "premise": premise,
        "premise_summary": summary_line(premise),
        "model": getattr(gen, "model", None),
        "style_card": bool(style_card),
        "created_at": _saved.get("created_at")
                      or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "out_dir": str(out_dir),
        "files": dict(_saved.get("files") or {}),
    }
    if lineage:
        # A re-forge is a second draft of a premise that already exists, so the
        # record keeps the link back to the family it came from. The old draft is
        # left untouched, and a scan for this key is how the same premise is
        # stopped from being paid for twice by accident.
        manifest[REFORGE_FROM] = lineage
    # Everything the interrupted run had already measured comes back: the audits,
    # the rhythm and repair decisions, the arc, the critic's verdict. The text was
    # never the thing a resume lacked - those measurements were, because nothing
    # wrote them down until the whole family finished.
    for _k, _v in _saved.items():
        if _k not in manifest and _k != "generation":
            manifest[_k] = _v
    manifest.setdefault("rhythm", {})
    manifest.setdefault("repair", {})
    done: list = list(_saved_record.get("done") or [])
    # A folder forged by the sub-stage-aware build can be resumed at the pass it
    # stopped in. One that predates it has no such record, so its accounts are taken
    # as they are - the behaviour it had before, kept deliberately.
    _sub_stages = bool(_saved_record.get("schema"))
    if resume:
        manifest["resumed_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

    def report(msg: str) -> None:
        if verbose:
            print(msg)

    report(f"     premise: {summary_line(premise)}")
    if resume and _saved:
        report("      [resume] %d recorded result(s) restored from the "
               "interrupted run" % len(_saved))

    def checkpoint(stage: str) -> None:
        """Record this stage's results where a later run can pick them up.

        Called after every stage, so the most a dropped connection can cost is
        the single call that was in flight - never the ones already paid for.
        """
        if stage not in done:
            done.append(stage)
        _record = {
            "schema": RESUME_SCHEMA,
            "archetype": archetype_key,
            "premise": premise,
            "model": getattr(gen, "model", None),
            "povs": list(povs),
            "titles": bool(titles),
            "rhythm": bool(rhythm),
            "arc": bool(arc),
            "seed": seed,
            "style_card": bool(style_card),
            "expected": family_stages_expected({"povs": list(povs),
                                                "titles": bool(titles)}),
            "done": list(done),
            "manifest": manifest,
        }
        # Top level as well as inside the manifest: reforged_into() scans for it,
        # and it should not have to walk every manifest to answer the question.
        if lineage or manifest.get(REFORGE_FROM):
            _record[REFORGE_FROM] = lineage or manifest.get(REFORGE_FROM)
        save_family_file(out_dir, _record)

    # What the mechanical scrub repaired, per account. Merged across every pass so
    # the run report can say what it fixed instead of leaving it invisible.
    _scrub_log: dict = {}

    def persist(fname: str, text: str, sub: str) -> str:
        """Put an account on disk the moment it exists, and name the sub-stage.

        Called after EVERY call that changes the text, so a dropped connection can
        never cost the calls already paid for: the latest text is on disk before the
        next call is made, and `done` says which pass produced it. That is what lets
        a resume pick up at the first pass it is missing rather than buying the whole
        account again.

        The text is scrubbed of its mechanical punctuation defects before it is
        written, and the scrubbed text is returned, so the pass that runs next
        starts from clean prose and the audit measures what is actually on disk.
        """
        text, _sc = scrub_prose(text)
        _prev = _scrub_log.setdefault(fname, {})
        for _k, _v in _sc.items():
            if _v:
                _prev[_k] = _prev.get(_k, 0) + _v
        manifest["files"][fname] = _write(out_dir / fname, text)
        checkpoint(sub)
        return text
    def read_draft(fname: str) -> str:
        """Read an account already on disk, repairing it if it predates the scrub.

        The resume and keep paths reuse what is on disk rather than buying it
        again. Running the scrub here means a family forged before these rules, or
        one whose write died mid-stage, is repaired the moment the forge touches it
        - instead of fossilising punctuation the rules now reject. The text as
        found is kept beside it as <name>.prescrub.
        """
        text = (out_dir / fname).read_text(encoding="utf-8")
        fixed, _sc = scrub_prose(text)
        if fixed != text:
            _write_text_retry(out_dir / (fname + ".prescrub"), text)
            _write_text_retry(out_dir / fname, fixed)
            _prev = _scrub_log.setdefault(fname, {})
            for _k, _v in _sc.items():
                if _v:
                    _prev[_k] = _prev.get(_k, 0) + _v
            report("      \u2702\ufe0f  %s scrubbed on read: %d fix(es) %s"
                   % (fname, _sc["total"],
                      ", ".join("%s %d" % (k, _sc[k]) for k in
                                ("quote_runs", "doubled_terminators",
                                 "doubled_stops", "stray_boundaries") if _sc.get(k))))
        return fixed

    # 1. bible
    report("  1/6 🧱 story bible")
    if resume and stage_artefact_ok(out_dir, "bible"):
        bible = json.loads((out_dir / "bible.json").read_text(encoding="utf-8"))
        _bmissing = [k for k in REQUIRED_BIBLE_KEYS if not bible.get(k)]
        if _bmissing:
            report(f"      \u26a0\ufe0f  bible on disk is missing {_bmissing} - "
                   "kept anyway, because the story already written was built "
                   "on it")
        checkpoint("bible")
        report("      [resume] bible kept from disk - no call")
    else:
        sys_p, usr_p = bible_prompts(arch, premise, seed, style_card, avoid_names)
        if dry_run:
            _write(out_dir / "bible.json", json.dumps({"premise": premise}, indent=2))
            _write(out_dir / "prompt_bible.txt", f"--- SYSTEM ---\n{sys_p}\n\n--- USER ---\n{usr_p}")
            report("      (dry run — prompt written to prompt_bible.txt, nothing spent)")
            return manifest
        bible = gen.chat_json(sys_p, usr_p, tag="bible")
        if not isinstance(bible, dict):
            raise RuntimeError(f"bible was not a JSON object: {type(bible).__name__}")
        _swapped = bible_off_premise(bible, premise)
        if _swapped:
            # The shape's own culprit is a real temptation and has produced two real
            # families. One corrective call, because a silent swap is a different
            # story that reads perfectly well - the worst kind of loss to find later.
            report("      \u26a0\ufe0f  the bible replaced the assigned cast: %s"
                   % "; ".join("%s was '%s' and the bible wrote '%s'"
                               % (s["field"], s["assigned"], s["wrote"])
                               for s in _swapped))
            _fix = "".join(
                "\n\nIMPORTANT - THE CAST IS FIXED AND YOU CHANGED IT.\n"
                "- The villain is '%s'. You wrote '%s'. Write the whole bible again "
                "with the assigned villain: same world, same injustice, same stakes, "
                "same shape, and the villain the premise names."
                % (s["assigned"], s["wrote"]) for s in _swapped)
            _retry = gen.chat_json(sys_p, usr_p + _fix, tag="bible:cast")
            if isinstance(_retry, dict) and not bible_off_premise(_retry, premise):
                bible = _retry
                report("      \u2705 the second bible keeps the assigned villain")
            else:
                # Keep what the run actually began with: a second bible that
                # repeated the swap is not an improvement, and churning would only
                # cost another family's worth of work at the next stage.
                report("      \u26a0\ufe0f  the second bible changed the cast again "
                       "- keeping the first and recording it")
        manifest["bible_cast_check"] = {
            "assigned_villain": premise.get("villain"),
            "off_premise": _swapped,
            "corrected": not bible_off_premise(bible, premise),
        }
        if _swapped:
            report("       cast check: assigned '%s', bible kept '%s'"
                   % (premise.get("villain"),
                      ((bible.get("villain") or {}).get("relationship"))))
        # The other wheel the shape talks the writer out of: the wrong itself.
        # petty_domestic suggests a broken thing and the 20 November bible wrote
        # one instead of the assigned "finishes the last of everything and never
        # replaces it". One corrective call, and the retry is kept only if it also
        # keeps the cast - otherwise the swap would move from one wheel to the next.
        _wrong = bible_wrong_off_premise(bible, premise)
        if _wrong:
            report("      \u26a0\ufe0f  the bible replaced the assigned wrong with its own "
                   "grievance: assigned '%s'"
                   % str(premise.get("injustice") or "")[:90])
            _wfix = ("\n\nIMPORTANT - THE WRONG IS FIXED AND YOU CHANGED IT.\n"
                     "The premise assigns this injustice, word for word:\n  \"%s\"\n"
                     "You wrote:\n  \"%s\"\n"
                     "Write the whole bible again so that `the_injustice` stages the "
                     "ASSIGNED wrong - the same act, by the same person, against the "
                     "same narrator - keeping the world, the cast and the shape you "
                     "already had. Do not substitute a different grievance."
                     % (premise.get("injustice"), _wrong[0]["wrote"]))
            _wretry = gen.chat_json(sys_p, usr_p + _wfix, tag="bible:wrong")
            if (isinstance(_wretry, dict)
                    and not bible_wrong_off_premise(_wretry, premise)
                    and not bible_off_premise(_wretry, premise)):
                bible = _wretry
                report("      \u2705 the second bible stages the assigned wrong")
            else:
                # Keep what the run actually began with, and say so: a second
                # bible that wrote its own wrong again is not an improvement, and
                # churning costs a family's worth of calls at the next stage.
                report("      \u26a0\ufe0f  the second bible wrote its own grievance again "
                       "- keeping the first and recording it")
        manifest["bible_wrong_check"] = {
            "assigned": premise.get("injustice"),
            "off_premise": _wrong,
            "corrected": not bible_wrong_off_premise(bible, premise),
        }
        missing = [k for k in REQUIRED_BIBLE_KEYS if not bible.get(k)]
        if missing:
            report(f"      ⚠️  bible is missing {missing} — the critic will flag it")
        manifest["files"]["bible.json"] = _write(
            out_dir / "bible.json", json.dumps(bible, indent=2, ensure_ascii=False))
        checkpoint("bible")

    # 2. origin
    report("  2/6 🎙️  narrator's story")
    _o_state = "buy" if not resume else None
    if resume and stage_artefact_ok(out_dir, "origin"):
        _o_state = "keep" if ("origin" in done or not _sub_stages) else "partial"
    if _o_state == "keep":
        origin = read_draft("origin.md")
        _alc = (manifest.get("arc_check") or {}).get("locate") or {}
        if _alc.get("arc"):
            report("       arc measured by the interrupted run: %s"
                   % arc_brief(_alc.get("arc") or {}, _alc.get("turn_pct")))
        else:
            report("       arc: the interrupted run recorded none - the critic "
                   "measures it again at stage 6")
        report("      [resume] narrator's story kept from disk - no call")
    else:
        if _o_state == "partial":
            # The draft survived; the stage did not. Re-buying it was a measured
            # loss (~6 calls for text already paid for), so only the passes that
            # never ran are run now.
            origin = read_draft("origin.md")
            _todo = [p for p in ("length", "rhythm", "repair", "arc")
                     if ("origin:%s" % p) not in done]
            report("      [resume] the narrator's story survived the drop - still "
                   "to run: %s (it is not bought again)"
                   % (", ".join(_todo) or "nothing"))
        else:
            sys_p, usr_p = origin_prompts(arch, bible, style_card)
            # A 1,255-word story is ~1,700 tokens of answer, and gpt-oss spends
            # reasoning against the same budget. The old 2,000 would have cut
            # the longest contract off mid-story.
            # 2,800 tokens of output on top of ~5,300 tokens of context is a 8,125-token
            # REQUEST, and the free tier's per-minute cap is 8,000 - the API answers
            # 413 before it writes a word, so no retry and no pacing can save it.
            # 2,400 fits the request under the cap with room for a 1,000-token draft;
            # a reply that long is ~1,500 words, twice the contract.
            origin = gen.chat(sys_p, usr_p, max_tokens=2400, tag="origin")
            origin = persist("origin.md", origin, "origin:draft")
        # Size first, tighten second. Both passes add sentences rather than stretch them, so
        # lengthening a draft that has already been tightened would put the long ones back.
        if "origin:length" not in done:
            origin, length_info = length_guard(gen, origin, "origin", verbose, arch=arch)
            manifest["length_guard"] = length_info
            origin = persist("origin.md", origin, "origin:length")
        if rhythm and "origin:rhythm" not in done:
            # Tightened here, before the POVs are written, so they inherit the final
            # text rather than a longer draft the reader will never see.
            origin, info = rhythm_pass(gen, origin, "origin", verbose, arch)
            manifest["rhythm"]["origin"] = info
            origin = persist("origin.md", origin, "origin:rhythm")
        if rhythm and "origin:repair" not in done:
            origin, rinfo = repair_pass(gen, origin, "origin", verbose,
                                        used_questions=used_questions, arch=arch)
            manifest["repair"]["origin"] = rinfo
            origin = persist("origin.md", origin, "origin:repair")
        # Checked while the origin is still the only account written, so the two POVs
        # inherit a story whose peak is already in the right place.
        if arc and "origin:arc" not in done:
            origin, arc_info = arc_pass(gen, origin, verbose,
                                        used_questions=used_questions, arch=arch)
            manifest["arc_check"] = arc_info
            _alc = (arc_info.get("locate") or {})
            if _alc:
                report("       arc: %s" % arc_brief(_alc.get("arc") or {},
                                                     _alc.get("turn_pct")))
            if not arc_info.get("applied"):
                report("       %s" % arc_info.get("reason", ""))
            origin = persist("origin.md", origin, "origin:arc")
        manifest["files"]["origin.md"] = _write(out_dir / "origin.md", origin)

    manifest["origin_audit"] = stamp_questions(audit_text(origin), used_questions)
    # "required" is the shape's call, not this line's: a shape that lands on a
    # statement (the rant shape does, RANT_SHAPE_SPEC 5) has deliberately NOT asked for a
    # question, and the 2026-11-01 live run printed "NO question (required)" at an
    # account that was right to land flat. Same duty check as the guards.
    report("       landing: %s"
           % ("question — \"%s\"" % manifest["origin_audit"]["closing_question"]
              if manifest["origin_audit"]["has_closing_question"]
              else ("NO question (required)" if _question_tagged("origin", arch)
                    else "statement (this shape lands flat)")))
    _oa = manifest["origin_audit"]
    report("       backstory: %d grounding sentence(s), %d word(s) | relationship %s, "
           "tenure %s%s"
           % (_oa["backstory_sentences"], _oa["backstory_words"],
              "yes" if _oa["backstory_relationship"] else "NO",
              "yes" if _oa["backstory_tenure"] else "NO",
              " (needs both and <=%d words)" % BACKSTORY_MAX_WORDS
              if backstory_penalty(_oa) else ""))

    report("       length: %s" % length_brief(manifest["origin_audit"], "origin"))

    checkpoint("origin")
    # 3. villain POV
    if "villain" in povs:
        report("  3/6 😈 villain's account")
        _v_state = "buy" if not resume else None
        if resume and stage_artefact_ok(out_dir, "villain"):
            _v_state = "keep" if ("villain" in done or not _sub_stages) else "partial"
        if _v_state == "keep":
            text = read_draft("villain_pov.md")
            manifest["files"]["villain_pov.md"] = "villain_pov.md"
            report("      [resume] villain's account kept from disk - no call")
        else:
            if _v_state == "partial":
                text = read_draft("villain_pov.md")
                report("      [resume] the villain's account survived the drop - "
                       "only the passes it never reached are run")
            else:
                sys_p, usr_p = villain_pov_prompts(bible, origin, style_card, arch=arch)
                # THE COMPLETION BUDGET IS PART OF THE REQUEST SIZE, and this call is the
                # biggest prompt the forge sends: the house spine plus a shape's own
                # villain_note plus the whole bible and origin. On 2026-11-01 the rant
                # shape's prompt plus a 2400-token budget came to 8,223 against the free
                # tier's 8,000 tokens/minute and Groq answered 413 - a request larger than
                # the window can never succeed, however patiently it is paced, so the
                # family stopped at this stage with no account to measure.
                # 1700 is not a squeeze: the band caps the account at 753 words (~1,000
                # tokens) and every call stays inside the window with room to spare.
                text = gen.chat(sys_p, usr_p, max_tokens=1700, tag="villain-pov")
                text = persist("villain_pov.md", text, "villain:draft")
            if "villain:length" not in done:
                text, _vlen = length_guard(gen, text, "villain_pov", verbose, arch=arch)
                manifest.setdefault("length_guard_povs", {})["villain_pov"] = _vlen
                text = persist("villain_pov.md", text, "villain:length")
            if rhythm and "villain:rhythm" not in done:
                text, info = rhythm_pass(gen, text, "villain_pov", verbose, arch)
                manifest["rhythm"]["villain_pov"] = info
                text = persist("villain_pov.md", text, "villain:rhythm")
            if rhythm and "villain:repair" not in done:
                text, rinfo = repair_pass(gen, text, "villain_pov", verbose,
                                          bible=bible, arch=arch)
                manifest["repair"]["villain_pov"] = rinfo
                text = persist("villain_pov.md", text, "villain:repair")
            if ("villain:remorse" not in done
                    and remorse_shortfall(audit_text(text, bible=bible))):
                text, _rfinfo = remorse_pass(gen, text, verbose, bible=bible)
                manifest["remorse_pass"] = _rfinfo
                text = persist("villain_pov.md", text, "villain:remorse")
            # THE TWO BEATS THE BRIEF KEEPS LOSING are enforced last, on the prose that
            # is actually shipping: the room turning by sentence two, and the cost on the
            # final line. Last, not first, because the passes above rewrite sentences - a
            # scaffold enforced before them is a scaffold they can undo. Only a shape
            # that declares the scaffold (the rant shape does) is held to it.
            if (arch or {}).get("villain_scaffold") and "villain:scaffold" not in done:
                import forge_villain_scaffold as _scaffold
                text, _sinfo = _scaffold.rewrite(gen, text, bible, verbose=verbose)
                manifest["villain_scaffold"] = _sinfo
                report("       scaffold: collapse %s, last line %s"
                       % (("sentence %d" % _sinfo["before"]["collapse_at"])
                          if _sinfo["before"]["collapse_at"] else "not found",
                          "kept" if _sinfo["before"]["last_ok"] else
                          ("rewritten" if _sinfo.get("applied") else "refused")))
                text = persist("villain_pov.md", text, "villain:scaffold")
            # ...and then the filler between them. The scaffold pass fixes WHERE the two
            # beats land; on 2026-11-02 it landed all three and the account still read
            # badly, because between the admission and the excuse sat eighteen sentences
            # of scenery ("I shifted in my seat, feeling uneasy as always"). The forge's
            # own filler rule cannot see those - it only counts sentences with nobody in
            # them - so forge_villain_padding deletes whole sentences that carry no fact,
            # and refuses to write unless the three beats and every protected token are
            # still there afterwards. No model call: this pass cannot invent a fact.
            if "villain:padding" not in done:
                import forge_villain_padding as _padding
                text, _pinfo = _padding.clean(text, bible)
                manifest["villain_padding"] = _pinfo
                if _pinfo["applied"]:
                    report("       padding: %d filler sentence(s) deleted, %d -> %d words"
                           % (len(_pinfo["dropped"]), _pinfo["before"]["words"],
                              _pinfo["after"]["words"]))
                else:
                    report("       padding: none kept (%s)" % _pinfo["reason"])
                text = persist("villain_pov.md", text, "villain:padding")
            # ...and the account has to stop talking about itself as somebody else. The
            # live family on 2026-11-02 opened "Victor Patel, my dad, shouted my new
            # name" - Victor Patel IS the man speaking - and confessed to reading out
            # "my legal name change", which was hers. Every word of that is grammatical,
            # which is why no pass above sees it: the beats ask what happened, the rules
            # ask what he admits, and nobody asks whose "my" it is. The bible answers
            # that question, so this pass needs no model and cannot invent a fact.
            if (arch or {}).get("villain_scaffold") and "villain:selfref" not in done:
                import forge_villain_selfref as _selfref
                text, _rinfo = _selfref.repair(text, bible)
                manifest["villain_selfref"] = _rinfo
                if _rinfo["changed"]:
                    report("       self-reference: %d sentence(s) re-attributed to him"
                           % len(_rinfo["changed"]))
                for _ref in _rinfo["refused"]:
                    report("       self-reference: #%d refused - %s"
                           % (_ref["at"], _ref["why"]))
                text = persist("villain_pov.md", text, "villain:selfref")
            manifest["files"]["villain_pov.md"] = _write(out_dir / "villain_pov.md", text)

        manifest["villain_audit"] = audit_text(text, bible=bible)
        report("       length: %s" % length_brief(manifest["villain_audit"],
                                                  "villain_pov"))
        _rem = remorse_stats(text, bible)
        manifest["villain_remorse"] = _rem
        report("       remorse: %d owned, %d retracted in place, %d excusing"
               % (_rem["own_sentences"], _rem["defused_own_sentences"],
                  _rem["justify_sentences"]))
        report("       spine: %s/close %s, %d excuse register(s) %s, "
               "%d excuse(s) before the first admission"
               % ("open" if _rem["shape_opens_on_admission"] else "NO",
                  "yes" if _rem["shape_closes_on_admission"] else "NO",
                  _rem["shape_registers"],
                  ",".join(_rem["shape_register_names"]) or "none",
                  _rem["shape_excuses_before_admission"]))
        checkpoint("villain")
    else:
        report("  3/6 😈 villain's account — skipped")

    # 4. bystander POV
    if "bystander" in povs:
        report("  4/6 👀 side character's account")
        scene = bystander_scene(bible)
        who = scene.get("lead")
        if scene["onlookers"] > 1:
            report("       telling it for the group of %d: %s (with %s)"
                   % (scene["onlookers"], who,
                      ", ".join(scene["others"]) or "no one else on the roster"))
        elif scene["onlookers"] == 1:
            report("       telling it for themselves: %s" % who)
        _b_state = "buy" if not resume else None
        if resume and stage_artefact_ok(out_dir, "bystander"):
            _b_state = "keep" if ("bystander" in done or not _sub_stages) else "partial"
        if _b_state == "keep":
            text = read_draft("bystander_pov.md")
            manifest["files"]["bystander_pov.md"] = "bystander_pov.md"
            report("      [resume] side character's account kept from disk - no call")
        else:
            if _b_state == "partial":
                text = read_draft("bystander_pov.md")
                report("      [resume] the side character's account survived the drop"
                       " - only the passes it never reached are run")
            else:
                sys_p, usr_p = bystander_pov_prompts(
                    bible, origin, who, style_card, scene=scene, arch=arch,
                    trait=(premise or {}).get("injustice"))
                text = gen.chat(sys_p, usr_p, max_tokens=2400, tag="bystander-pov")
                text = persist("bystander_pov.md", text, "bystander:draft")
            if "bystander:length" not in done:
                text, _blen = length_guard(gen, text, "bystander_pov", verbose, arch=arch)
                manifest.setdefault("length_guard_povs", {})["bystander_pov"] = _blen
                text = persist("bystander_pov.md", text, "bystander:length")
            if rhythm and "bystander:rhythm" not in done:
                text, info = rhythm_pass(gen, text, "bystander_pov", verbose, arch)
                manifest["rhythm"]["bystander_pov"] = info
                text = persist("bystander_pov.md", text, "bystander:rhythm")
            if rhythm and "bystander:repair" not in done:
                text, rinfo = repair_pass(gen, text, "bystander_pov", verbose, scene=scene,
                                          arch=arch,
                                          used_questions=used_questions)
                manifest["repair"]["bystander_pov"] = rinfo
                text = persist("bystander_pov.md", text, "bystander:repair")
            manifest["files"]["bystander_pov.md"] = _write(out_dir / "bystander_pov.md", text)

        manifest["bystander_audit"] = stamp_questions(audit_text(text, scene),
                                                      used_questions)
        manifest["bystander_scene"] = scene
        _ba = manifest["bystander_audit"]
        report("       length: %s" % length_brief(_ba, "bystander_pov"))
        if _ba.get("onlooker_mode"):
            report("       %s voice: %d group cue(s)%s"
                   % (_ba["onlooker_mode"], _ba.get("onlooker_group_cues", 0),
                      " (needs %d)" % ONLOOKER_GROUP_MIN_CUES
                      if _ba["onlooker_mode"] == "group" else ""))
        report("       landing: %s"
               % ("question — \"%s\"" % _ba["closing_question"]
                  if _ba.get("has_closing_question")
                  else "NO question (required)"))
        checkpoint("bystander")
    else:
        report("  4/6 👀 side character's account — skipped")

    # What the mechanical scrub repaired. Reported because it is invisible in the
    # prose once it is fixed, and because an account that needed its punctuation
    # repaired is worth seeing before the critic does.
    if _scrub_log:
        manifest["scrub"] = {k: dict(v) for k, v in _scrub_log.items()}
        _labels = ("quote_runs", "doubled_terminators", "doubled_stops",
                   "stray_boundaries")
        if any(v.get("total") for v in _scrub_log.values()):
            for _fn, _v in _scrub_log.items():
                if _v.get("total"):
                    report("       \u2702\ufe0f  %s scrub: %d fix(es) - %s"
                           % (_fn.replace(".md", ""), _v["total"],
                              ", ".join("%s %d" % (n, _v[n]) for n in _labels
                                        if _v.get(n))))
        else:
            report("       \u2702\ufe0f  prose scrub: nothing to fix")

    # The residue the mechanical scrub cannot take: a full stop that cut a sentence
    # in half, where the piece after it has no verb. Reported per account, so a
    # fragment that survived generation, the rhythm pass and the repair pass is
    # visible in the batch report instead of only in the prose.
    _stray = [(k, v) for k, v in (("origin", manifest.get("origin_audit")),
                                  ("villain", manifest.get("villain_audit")),
                                  ("bystander", manifest.get("bystander_audit")))
              if v and v.get("stray_openers")]
    if _stray:
        for _acc, _v in _stray:
            report("       \U0001f6a9 %s: %d stray full stop(s) - the piece after "
                   "the period is not a sentence: %s"
                   % (_acc, _v["stray_openers"],
                      "; ".join((_v.get("stray_opener_examples") or [])[:2])))

    # drift: how far each finished account sits from the card its prompt aimed at.
    # Report only - it never rewrites anything. The point is that a family which missed the
    # vibe shows up in the batch report, in run_report.json and in the index rather than
    # only being noticeable in the prose.
    drift: dict = {}
    for _account, _fname in (("origin", "origin.md"), ("villain", "villain_pov.md"),
                             ("bystander", "bystander_pov.md")):
        _p = out_dir / _fname
        if not _p.exists():
            continue
        _body = _p.read_text(encoding="utf-8").strip()
        if _body:
            drift[_account] = card_drift(_body, style_card, _account, arch)
    if drift:
        manifest["drift"] = drift
        if style_card:
            report("     \U0001f3af drift vs the card (report only)")
            for _account in ("origin", "villain", "bystander"):
                _d = drift.get(_account)
                if not _d:
                    continue
                report("       %-10s %s" % (_account + ":", " | ".join(drift_lines(_d))))
                if _d["flags"]:
                    report("       %-10s \U0001f6a9 %s" % ("", "; ".join(_d["flags"])))
        else:
            report("     \U0001f3af drift not measured - no style card")

    # 4b. family overlap - rule 4.5.7
    # The one check the family rules are actually about, and the last one to exist:
    # the cross-episode overlap in forge_tiktok.py compares an account against other
    # VIDEOS, never against its own sibling. Measured on the 55 families written
    # before this, 43 borrowed their sibling's wording - so this is not a guard
    # against a rare fault, it is the fault every family had.
    _fam_texts: dict = {}
    _fam_after: dict = {}
    for _acct, _fname in (("origin", "origin.md"), ("villain_pov", "villain_pov.md"),
                          ("bystander_pov", "bystander_pov.md")):
        if _acct == "bystander_pov" and "bystander" not in povs:
            # The room is held, not shipped, so it is not this rule's business and
            # must not be paid for: a family is two accounts.
            continue
        _p = out_dir / _fname
        if _p.exists():
            _body = _p.read_text(encoding="utf-8").strip()
            if _body:
                _fam_texts[_acct] = _body
    if len(_fam_texts) > 1:
        report("  4b \U0001f46f family overlap - rule 4.5.7")
        _fam_after, _fov = family_overlap_pass(gen, _fam_texts, verbose)
        manifest["family_overlap"] = _fov
        for _acct, _body in _fam_after.items():
            if _body == _fam_texts.get(_acct):
                continue          # not touched: no call, no write, no re-audit
            _fname = {"origin": "origin.md", "villain_pov": "villain_pov.md",
                      "bystander_pov": "bystander_pov.md"}[_acct]
            # A reworded account is a new length measurement. The rewrite is briefed
            # to keep every beat, but "keep the beats" is not a word count, and the
            # contract is the whole point of the pass.
            _lo, _hi = word_band(_acct)
            if not _lo <= len(_body.split()) <= _hi:
                _body, _lfix = length_guard(gen, _body, _acct, verbose, arch=arch)
                manifest.setdefault("length_guard_povs", {})[_acct] = _lfix
            manifest["files"][_fname] = _write(out_dir / _fname, _body)
            # Everything below describes the text THIS pass wrote, so the dict the
            # length contract is measured from has to carry the guarded body too.
            # It did not until 2026-10-23: a villain account the overlap repair
            # left 216 words short was lengthened on disk and then called short by
            # the contract, which blocked publication for a reason that was not
            # true of the file it was blocking.
            _fam_after[_acct] = _body
            # drift and remorse_stats ran before this block, on the pre-guard text.
            # Both are free (no model call), so re-stamp the ones that exist rather
            # than report an audit of an account that is no longer on disk.
            _dk = {"origin": "origin", "villain_pov": "villain",
                   "bystander_pov": "bystander"}[_acct]
            if _dk in drift:
                drift[_dk] = card_drift(_body, style_card, _dk, arch)
            if _acct == "villain_pov":
                manifest["villain_remorse"] = remorse_stats(_body, bible)
            if _acct == "origin":
                origin = _body
                manifest["origin_audit"] = stamp_questions(audit_text(_body),
                                                           used_questions)
            elif _acct == "villain_pov":
                manifest["villain_audit"] = audit_text(_body, bible=bible)
            else:
                manifest["bystander_audit"] = stamp_questions(
                    audit_text(_body, manifest.get("bystander_scene")), used_questions)
            report("      \u2702\ufe0f  %s re-audited: %s"
                   % (_acct, length_brief(manifest[
                       {"origin": "origin_audit", "villain_pov": "villain_audit",
                        "bystander_pov": "bystander_audit"}[_acct]], _acct)))
    else:
        _fam_after = _fam_texts
        report("  4b \U0001f46f family overlap \u2014 only one account, nothing to compare")

    # 4c. continuity - one premise, several accounts, one set of facts
    # Rule 4.5.7 compares WORDING. Nothing compared the facts, and the first rebuilt
    # family shipped two accounts that disagreed about whose job, rent and sister they
    # were. This runs on the shipped text, and it REPAIRS what it finds: one audit call,
    # one rewrite call per offending account, then a second audit that has to agree the
    # rewrite worked - and a theft that moved into a new sentence is refused, not kept.
    # A "clean" costs a confirming audit, because one clean reading is a sample (see
    # CONTINUITY_CONFIRM). All of it runs before the length, filler and commentary
    # measurements below, so those measure the text that will actually ship.
    if len(_fam_after) > 1 and "origin" in _fam_after:
        # A resume must not re-buy a verdict it already has: the check is a model
        # call, and "continue this family" is not a request to spend again.
        _prev_cont = ((read_family_file(out_dir).get("manifest") or {})
                      .get("continuity")) if resume else None
        if _prev_cont:
            manifest["continuity"] = _prev_cont
            report("      [resume] continuity kept from disk - no call")
        else:
            report("  4c \U0001f9e9 continuity - do the accounts agree on the facts?")
            _cont_texts, _cont = continuity_repair_rounds(gen, dict(_fam_after),
                                                          bible=bible)
            manifest["continuity"] = _cont
            for _acct, _body in _cont_texts.items():
                if _body == _fam_after.get(_acct):
                    continue          # not touched: no write, no re-measure
                _fname = {"origin": "origin.md", "villain_pov": "villain_pov.md",
                          "bystander_pov": "bystander_pov.md"}[_acct]
                manifest["files"][_fname] = _write(out_dir / _fname, _body)
                _fam_after[_acct] = _body

    # The length contract, on the text that will actually ship. The guard is
    # best-effort per account and can be beaten by a model that will not lengthen;
    # this is the measurement the gate near the critic reads, and the number the run
    # report prints next to the account's word count.
    _shipped = [a for a in ("origin", "villain_pov") if a in _fam_after]
    if "bystander" in povs and "bystander_pov" in _fam_after:
        _shipped.append("bystander_pov")
    _lc = measure_length_contract(_fam_after, _shipped)
    if _lc["accounts"]:
        manifest["length_contract"] = _lc
        if _lc["ok"]:
            report("      \u2705 length: every shipped account is inside %d-%d"
                   % (STORY_MIN_WORDS, STORY_MAX_WORDS))
        else:
            for _acct in _lc["missed"]:
                _v = _lc["accounts"][_acct]
                report("      \U0001f6a9 length: %s is %d words - %d %s the %d-%d band"
                       % (_acct, _v["words"], _v["short_by"] or _v["over_by"],
                          "under" if _v["short_by"] else "over",
                          _v["band"][0], _v["band"][1]))

    # Filler: every word in band and half the account is scenery is still not a
    # story. Measured on the text that ships, next to the length contract.
    _fill = measure_filler(_fam_after, _shipped)
    if _fill["accounts"]:
        manifest["filler"] = _fill
        for _acct in _fill["missed"]:
            _v = _fill["accounts"][_acct]
            report("      \U0001f6a9 filler: %s is %.1f%% room - %d sentence(s) with "
                   "nobody in them (limit %.1f%%): %s"
                   % (_acct, _v["pct"], _v["filler_sentences"], FILLER_MAX_PCT,
                      (_v["examples"] or [""])[0][:70]))
        if _fill["ok"]:
            report("      \u2705 filler: no account is more than %.1f%% room"
                   % FILLER_MAX_PCT)

    # Commentary: every word in band and every sentence carrying an "I" is not the
    # same as a story told. filler_stats() cannot see a padded sentence that names
    # its narrator, so this counts the ones that name nobody and check nothing.
    _com = measure_commentary(_fam_after, _shipped)
    if _com["accounts"]:
        manifest["commentary"] = _com
        for _acct in _com["missed"]:
            _v = _com["accounts"][_acct]
            report("      \U0001f6a9 commentary: %s is %.1f%% opinion - %d sentence(s) "
                   "with no number, quote or name (limit %.1f%%): %s"
                   % (_acct, _v["pct"], _v["sentences"], COMMENTARY_MAX_PCT,
                      (_v["examples"] or [""])[0][:70]))
        if _com["ok"]:
            report("      \u2705 commentary: no account is more than %.1f%% opinion"
                   % COMMENTARY_MAX_PCT)

    # 5. titles
    # Written after the POVs so each title sees the finished accounts, and spoken
    # first by the pipeline, so this is the one line every viewer hears.
    if titles:
        report("  5/6 \U0001f3f7\ufe0f  titles")
        t_texts = {"origin": origin}
        for _key, _fname in (("villain", "villain_pov.md"),
                             ("bystander", "bystander_pov.md")):
            _p = out_dir / _fname
            if _p.exists():
                _body = _p.read_text(encoding="utf-8").strip()
                if _body:
                    t_texts[_key] = _body
        _saved_titles = None
        if resume and stage_artefact_ok(out_dir, "titles"):
            try:
                _saved_titles = json.loads(
                    (out_dir / "titles.json").read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, UnicodeDecodeError):
                _saved_titles = None
        if _saved_titles:
            t_titles = _saved_titles.get("titles") or {}
            t_audit = _saved_titles.get("audit") or {}
            # A stored file always carries its audit; this only stops a folder
            # saved before the audit existed from being read as a fresh failure.
            t_audit.setdefault("ok", True)
            t_info = dict(_saved_titles.get("pass") or {})
            manifest["titles"] = {"final": t_titles, "audit": t_audit,
                                  "pass": t_info, "resumed": True}
            report("      [resume] titles kept from disk - no call")
        else:
            t_titles, t_audit, t_info = title_pass(
                gen, t_texts, style_card, verbose,
                onlookers=int((manifest.get("bystander_scene") or {}).get("onlookers") or 0),
                arch=arch, bible=bible)
            manifest["titles"] = {"final": t_titles, "audit": t_audit, "pass": t_info}
        # A brand-new folder normally has nothing to protect, but run_family can be
        # pointed at one that already holds titles, so this is the same guard the
        # --retitle path uses: a call that failed, or a reply that came back short,
        # must never leave the family with fewer titles than it already had.
        _kept = retitle_guard(read_title_file(out_dir / "titles.json"), t_titles, t_info)
        if _kept:
            report("       \u21bb kept the titles already in the folder (%s)" % _kept)
        else:
            manifest["files"]["titles.json"] = _write(
                out_dir / "titles.json",
                json.dumps({"titles": t_titles, "audit": t_audit, "pass": t_info},
                           indent=2, ensure_ascii=False))
        if t_titles:
            for _key in ("origin", "villain", "bystander"):
                if _key in t_titles:
                    _ok = (t_audit.get(_key) or {}).get("ok")
                    report("       %-10s %s \"%s\""
                           % (_key + ":", "\u2713" if _ok else "\U0001f6a9",
                              t_titles[_key]))
            if not t_audit.get("ok"):
                report("       \U0001f6a9 title problems survived the repair: %s"
                       % "; ".join(title_issues(t_audit)[:2]))
        else:
            report("       \u26a0\ufe0f  no titles came back")
    else:
        report("  5/6 \U0001f3f7\ufe0f  titles \u2014 skipped")

    checkpoint("titles")
    # 6. critic
    report("  6/6 \U0001f9d0 critic pass")
    # A repair rewrites an account the critic already scored, so the verdict has
    # to be re-bought with it - otherwise the manifest records a judgement of
    # prose that is no longer in the folder. See --repair-family.
    if resume and not refresh_critic and stage_artefact_ok(out_dir, "critic"):
        critique = json.loads((out_dir / "critique.json").read_text(encoding="utf-8"))
        report("      [resume] critic verdict kept from disk - no call")
    else:
        sys_p, usr_p = critic_prompts(arch, bible, origin, premise, style_card)
        critique = gen.chat_json(sys_p, usr_p, tag="critique")
    # The deterministic audit rides along, so a generous model score cannot hide
    # a stock-phrase regression.
    critique["local_audit"] = manifest["origin_audit"]
    # The critic quotes the three turning points; this locates each quote in the
    # finished draft and measures where the climax really lands, so the arc is checked
    # rather than taken on trust.
    critique["arc_actual"] = arc_report(origin, critique.get("arc"))
    manifest["arc"] = critique["arc_actual"]
    if critique.get("parse_failed"):
        print("      🚩 critic reply could not be parsed — reporting NO score rather "
              "than a fake one; the raw reply is kept in critique.json")
    manifest["files"]["critique.json"] = _write(
        out_dir / "critique.json", json.dumps(critique, indent=2, ensure_ascii=False))
    manifest["overall"] = critique.get("overall")
    manifest["publishable"] = critique.get("publishable")
    # The verdicts that outrank the critic. A model scoring the prose cannot see that
    # the family reused its own wording (rule 4.5.7) - it reads one account at a time -
    # so that finding is applied here, where `publishable` is still being decided,
    # rather than reported next to a flag that says the opposite.
    _blockers = publish_blockers(manifest)
    manifest["publishable_blocked_by"] = _blockers
    if _blockers and manifest.get("publishable"):
        manifest["publishable"] = False
        manifest["publishable_withheld"] = bool(critique.get("publishable"))
        report("       \U0001f6a9 publishable withheld \u2014 %s"
               % ", ".join(_blockers))
    manifest["bible"] = bible
    # Retired into the ledger by record_run(), so the next family cannot close on the same
    # question - see load_state()/record_run().
    manifest["closing_questions"] = {
        _k: (manifest.get(_k + "_audit") or {}).get("closing_question", "")
        for _k in QUESTION_TAGS
    }
    checkpoint("critic")
    return manifest


def _write(path: Path, text: str) -> str:
    _write_text_retry(path, text)
    return path.name


# ---------------------------------------------------------------------------
# offline self-test — no API key, no network
# ---------------------------------------------------------------------------

class _StubGenerator:
    model = "stub"

    def __init__(self, origin_text: str):
        self.origin_text = origin_text
        self.seen_tags: list[str] = []

    def chat(self, system, user, *, max_tokens=1500, temperature=0.9, tag=""):
        self.seen_tags.append(tag)
        if "story architect" in system:
            return ('```json\n{"family_title": "Test Family", "narrator": {"name": "Ada"}, '
                    '"villain": {"name": "Rex"}, "side_characters": [{"name": "Mo", "role": "watcher"}], '
                    '"the_injustice": "x", "escalation_ladder": ["a", "b"], "vindication": "y", '
                    '"anchors": ["11 years", "$4,200"], "villains_secret": "s"}\n```')
        if "title card for a faceless" in system:
            return ('{"origin": {"title": "I paid her rent for seven years and she paid me back", '
                    '"why": "the situation and the wrong"}, '
                    '"villain": {"title": "I let her cover my shifts because I was '
                    'drowning; it cost me my job", "why": "deed, excuse, cost"}, '
                    '"bystander": {"title": "I heard about it in the hallway and said '
                    'nothing", "why": "light, witnessing"}}')
        if "headline editor" in system:
            return ('{"origin": {"title": "I paid her rent for seven years and she paid me back"}, '
                    '"villain": {"title": "I let her cover my shifts because I was '
                    'drowning; it cost me my job"}, '
                    '"bystander": {"title": "I heard about it in the hallway and said '
                    'nothing"}}')
        if "ruthless story editor" in system:
            return ('{"scores": {"emotional_stakes": 8, "voice_naturalness": 9, "safety": 10}, '
                    '"overall": 8.5, "publishable": true, "fixes": ["tighten paragraph 3"], '
                    '"stock_phrasing_detected": [], "missing_anchors": []}')
        if "villain's point of view" in system:
            return "I did what I had to. (stub villain)"
        if "SIDE CHARACTER" in system:
            return "I saw it and said nothing. (stub bystander)"
        return self.origin_text

    def chat_json(self, system, user, *, max_tokens=2200, tag="", json_mode=False,
                  effort="low"):
        return extract_json(self.chat(system, user, tag=tag))


def selftest() -> int:
    import tempfile

    print("=== story_forge selftest (no API key, no network) ===")
    failures: list[str] = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        print(f"  {'PASS' if cond else 'FAIL'}  {name}"
              f"{(' — ' + detail) if detail and not cond else ''}")
        if not cond:
            failures.append(name)

    # JSON extraction
    check("extract_json: plain", extract_json('{"a": 1}') == {"a": 1})
    check("extract_json: fenced", extract_json('```json\n{"a": 2}\n```') == {"a": 2})
    check("extract_json: chatty", extract_json('Sure:\n{"a": 3}\nDone.') == {"a": 3})
    check("extract_json: trailing comma", extract_json('{"a": [1, 2,],}') == {"a": [1, 2]})
    try:
        extract_json("no json here")
        check("extract_json: rejects junk", False, "no exception")
    except ValueError:
        check("extract_json: rejects junk", True)

    # audit
    dirty = "We met in July. Then it hit me. Wait, it gets worse. If this didn't work, part 1."
    a_dirty = audit_text(dirty)
    check("audit: catches stock phrases", a_dirty["stock_phrase_total"] >= 3,
          str(a_dirty["stock_phrase_hits"]))
    check("audit: names them", "then it hit me" in a_dirty["banned_terms_present"])
    clean = "Eleven years at that desk. $4,200 a month. They took the coffee machine first."
    a_clean = audit_text(clean)
    check("audit: clean text is zero", a_clean["stock_phrase_total"] == 0)
    check("audit: counts sentences", a_clean["sentences"] == 3, str(a_clean))
    check("audit: counts words", a_clean["words"] == 14, str(a_clean["words"]))

    # A full stop inside a closing quote still ends a sentence. The naive split merged
    # two spoken sentences into one, which inflated every length metric and made the
    # rhythm pass chase run-ons that did not exist.
    _quoted = 'He said, "This does not match." I checked the ledger. It was wrong.'
    check("sentences: a closing quote does not swallow the boundary",
          len(split_sentences(_quoted)) == 3, str(split_sentences(_quoted)))
    check("sentences: a title abbreviation is not a boundary",
          len(split_sentences("Ms. Santos walked in. The room went quiet.")) == 2,
          str(split_sentences("Ms. Santos walked in. The room went quiet.")))
    check("sentences: plain text still splits on full stops",
          len(split_sentences("One. Two. Three.")) == 3)
    # He said, "This does not match."  = 6 words, not 3: the quoted sentence is
    # injected into the sentence that introduces it, which is exactly what a reader
    # hears. 6 / 4 / 3 is the correct measurement, not the 3 / 4 / 3 I first wrote.
    check("sentences: length metrics agree with the splitter",
          sentence_lengths(_quoted) == [6, 4, 3], str(sentence_lengths(_quoted)))
    check("sentences: paragraph breaks are preserved for the splitter",
          len(split_long_sentences("A short one.\n\nAnother short one.")[0].split("\n\n")) == 2)

    # the generation-time sentence law must reach every writer prompt, and the audit
    # must measure the same ceiling it states — otherwise the rule is decoration
    _card = {"tone": "test", "sentence_length": "median 9 words"}
    _arch = ARCHETYPES["corporate_injustice"]
    _bible = {"narrator": {"name": "Ana"}, "side_characters": [{"name": "Rui"}]}
    writer_prompts = {
        "origin": origin_prompts(_arch, _bible, _card)[0],
        "villain": villain_pov_prompts(_bible, "placeholder text.", _card)[0],
        "bystander": bystander_pov_prompts(_bible, "placeholder text.", "Rui", _card)[0],
    }
    # INVERTED: the law used to be required in all three writer prompts. It now briefs
    # the post-generation repair pass instead, so the assertion follows the design.
    check("sentence law is no longer in any writer prompt",
          not any("ONE CLAUSE PER SENTENCE" in p for p in writer_prompts.values()),
          str([k for k, p in writer_prompts.items() if "ONE CLAUSE PER SENTENCE" in p]))
    # --law-in-writer is the A/B switch. Absent by default (checked above) AND
    # present in all three writers when it is on, or the experiment measures
    # nothing at all.
    _saved_law = WRITER_SENTENCE_LAW
    globals()["WRITER_SENTENCE_LAW"] = True
    try:
        _law_writers = {
            "origin": origin_prompts(_arch, _bible, _card)[0],
            "villain": villain_pov_prompts(_bible, "placeholder text.", _card)[0],
            "bystander": bystander_pov_prompts(_bible, "placeholder text.", "Rui",
                                               _card)[0],
        }
    finally:
        globals()["WRITER_SENTENCE_LAW"] = _saved_law
    check("--law-in-writer briefs all three writer prompts",
          all("ONE CLAUSE PER SENTENCE" in p for p in _law_writers.values()),
          str([k for k, p in _law_writers.items()
               if "ONE CLAUSE PER SENTENCE" not in p]))
    _repair_sys = repair_prompts("text", ["fix this"])[0]
    check("the repair pass carries the sentence law and its measured ceiling",
          SENTENCE_LAW in _repair_sys
          and f"past {RHYTHM_HARD_MAX} words" in _repair_sys)
    check("audit reports rhythm on every draft",
          {"median_words_per_sentence", "pct_sentences_over_hard", "longest_sentence"}
          <= set(audit_text("One two. Three four five six.")))

    # pacing is token-aware: a fixed interval cannot work when call cost varies 3x
    _real_sleep, _real_time = time.sleep, time.time
    _clock = [1000.0]
    time.sleep = lambda secs: _clock.__setitem__(0, _clock[0] + secs)
    time.time = lambda: _clock[0]
    try:
        _g = object.__new__(RateLimitedGroq)
        _g.tpm, _g.min_interval, _g.verbose = 1000, 10.0, False
        _g._last_call, _g._window, _g.seconds_waited, _g.tokens_used = 0.0, [], 0.0, 0
        _g._pace(_g._estimate("s" * 400, "u" * 400, 300))
        check("pace: a call that fits waits not at all", _g.seconds_waited == 0.0)
        _g._window, _g._last_call = [(1000.0, 700)], 1000.0
        _g._pace(400)
        check("pace: waits out the oldest tokens when the minute is full",
              _g.seconds_waited >= 60.0, f"{_g.seconds_waited}s")
        _g._window, _g.seconds_waited = [], 0.0
        _g._pace(99999)
        check("pace: an oversized call does not wait forever", _g.seconds_waited == 0.0)
    finally:
        time.sleep, time.time = _real_sleep, _real_time

    class _Exc:
        class response:
            headers = {"retry-after": "12.5"}
    class _NoHeaders:
        class response:
            headers = {}
    check("pace: the server's retry-after is honoured",
          RateLimitedGroq._server_retry_after(_Exc) == 12.5)
    check("pace: no retry-after falls back to our own window",
          RateLimitedGroq._server_retry_after(_NoHeaders) is None)

    class _Daily:
        class response:
            headers = {"retry-after": "1256.7"}
        body = {"error": {"message": "Rate limit reached for model x on tokens per day "
                                     "(TPD): Limit 200000, Used 199406, Requested 3503."}}
    check("pace: a daily-limit backoff is not truncated to seconds",
          RateLimitedGroq._server_retry_after(_Daily) == 1256.7)
    check("pace: the server's reason is surfaced, not swallowed",
          "tokens per day" in RateLimitedGroq._limit_reason(_Daily))

    # a reasoning model that emits no JSON at all reports a 400, and that must retry
    # with a bigger budget instead of killing the family
    class _FakeModels:
        def __init__(self):
            self.calls = []

        def create(self, **kw):
            self.calls.append(kw)
            if len(self.calls) == 1:
                raise RuntimeError("Error code: 400 - json_validate_failed, "
                                   "failed_generation: ''")
            class _M:
                content = "{}"
            class _C:
                finish_reason = "stop"
                message = _M()
            class _U:
                total_tokens = 10
            class _R:
                choices = [_C()]
                usage = _U()
            return _R()

    class _FakeClient:
        def __init__(self):
            self.chat = type("chat", (), {})()
            self.chat.completions = _FakeModels()

    _rg = object.__new__(RateLimitedGroq)
    _rg.model, _rg.min_interval, _rg.verbose = "fake", 0.0, False
    _rg.max_retries = 3
    _rg.tpm, _rg._last_call, _rg._window = 10 ** 9, 0.0, []
    _rg.calls, _rg.retries, _rg.seconds_waited, _rg.tokens_used = 0, 0, 0.0, 0
    _rg._client = _FakeClient()
    try:
        out = _rg.chat("sys", "usr", max_tokens=100, tag="t", json_mode=True)
        attempts = _rg._client.chat.completions.calls
        check("json: an empty JSON 400 is retried, not fatal", out == "{}")
        check("json: the retry buys a bigger budget",
              attempts[1]["max_tokens"] > attempts[0]["max_tokens"],
              str([a["max_tokens"] for a in attempts]))
        check("json: the retry stops the model thinking",
              attempts[1]["extra_body"]["reasoning_effort"] == "low")
    except Exception as exc:
        check("json: an empty JSON 400 is retried, not fatal", False, repr(exc))

    # 2026-10-23: a dropped socket arrives as APIConnectionError, a name the retry
    # list did not contain, so one flaky minute killed a repair that would have
    # worked - and was then reported as the model refusing to rewrite.
    class _DropOnce:
        def __init__(self):
            self.calls = 0

        def create(self, **kw):
            self.calls += 1
            if self.calls == 1:
                raise ConnectionError("Connection error.")

            class _C:
                finish_reason = "stop"
                message = type("m", (), {"content": "repaired prose"})()

            class _U:
                total_tokens = 10

            class _R:
                choices = [_C()]
                usage = _U()

            return _R()

    _drop = _DropOnce()
    _rg2 = object.__new__(RateLimitedGroq)
    _rg2.model, _rg2.min_interval, _rg2.verbose = "fake", 0.0, False
    _rg2.max_retries, _rg2.tpm = 3, 10 ** 9
    _rg2._last_call, _rg2._window = 0.0, []
    _rg2.calls, _rg2.retries, _rg2.seconds_waited, _rg2.tokens_used = 0, 0, 0.0, 0
    _rg2._client = type("c", (), {})()
    _rg2._client.chat = type("chat", (), {})()
    _rg2._client.chat.completions = _drop
    _real_sleep = time.sleep
    time.sleep = lambda *_: None          # the backoff is real; the waiting is not
    try:
        _dout = _rg2.chat("sys", "usr", max_tokens=100, tag="t")
    except Exception as exc:
        _dout = None
        check("retry: a dropped connection is retried, not fatal", False, repr(exc))
    finally:
        time.sleep = _real_sleep
    check("retry: a dropped connection is retried, not fatal",
          _dout == "repaired prose", repr(_dout))
    check("retry: the dropped connection costs one retry, not six", _drop.calls == 2,
          str(_drop.calls))

    # the rhythm pass must not buy two model calls to fix one outlier
    class _RhythmStub:
        def __init__(self, text):
            self.text, self.n = text, 0

        def chat(self, system, user, **kw):
            self.n += 1
            return self.text          # an unchanged rewrite, which must be rejected

    _real_split = split_long_sentences
    try:
        globals()["split_long_sentences"] = lambda t, hard_max=RHYTHM_HARD_MAX: (t, 0)
        outlier = " ".join(f"word{i}" for i in range(30)) + "."
        in_band = "One two three four five. " * 9 + outlier
        _s1 = _RhythmStub(in_band)
        _out1, _info1 = rhythm_pass(_s1, in_band, "t", verbose=False)
        check("rhythm: one attempt when only an outlier remains", _s1.n == 1, f"{_s1.n} calls")
        check("rhythm: the kept text is what the report describes",
              _info1["after"] == rhythm_stats(_out1), str(_info1["after"]))
        check("rhythm: a rejected candidate is reported as rejected, not as the result",
              not _info1["applied"] and _out1 == in_band)
        long_run = ("This is a very long sentence that keeps going well past the limit "
                    "and then continues on some more words here. ") * 6
        _s2 = _RhythmStub(long_run)
        rhythm_pass(_s2, long_run, "t", verbose=False)
        check("rhythm: two attempts when the whole draft is still long", _s2.n == 2, f"{_s2.n} calls")
        _clean = _RhythmStub("One two. Three four. Five six. Seven eight. Nine ten.")
        rhythm_pass(_clean, _clean.text, "t", verbose=False)
        check("rhythm: no model call at all when already in band", _clean.n == 0, f"{_clean.n} calls")
        # The landing must survive an ACCEPTED rhythm rewrite too. This pass is judged
        # on the long tail alone, so a rewrite could shorten every run-on AND delete
        # the mandatory closing question, and be adopted for the rhythm. See
        # restore_landing().
        _run_on = ("This is a very long sentence that keeps going well past the limit "
                   "and then continues on some more words here. ")
        _landed_draft = _run_on * 6 + "Did you ever stay quiet?"
        _shorter = ("This is a long sentence. It keeps going past the limit. "
                    "Then it continues with more words. ") * 6
        _s3 = _RhythmStub(_shorter)
        _out3, _info3 = rhythm_pass(_s3, _landed_draft, "origin", verbose=False)
        check("rhythm: the rewrite really was accepted on the tail",
              _info3["applied"], str(_info3))
        check("rhythm: an accepted rewrite that drops the landing gets it back",
              (_info3.get("landing") or {}).get("restored")
              and closing_question_stats(_out3)["has_question"], str(_info3))
        check("rhythm: the restored landing is the draft's own question",
              closing_question_stats(_out3)["question"] == "Did you ever stay quiet?",
              _out3[-60:])
        # The pass exists to fix the RHYTHM, and the median is the rhythm. Measured on
        # a live 120b family: a rewrite took pct_over_hard 12.2 -> 10.0 and left the
        # median at 15.0 exactly where it found it, and was accepted as an improvement.
        def _s15(i):
            return ("this sentence number %d carries fifteen whole words inside it right "
                    "now ok" % i)
        _run_on = ("this one sentence keeps going and going and never really stops until "
                   "it has run well past any reasonable length for a spoken line here now")
        _long = ". ".join(_s15(i) for i in range(1, 7)) + ". " + _run_on + "."
        _tail_only = ". ".join(_s15(i) for i in range(1, 9)) + "."
        _o4, _i4 = rhythm_pass(_RhythmStub(_tail_only), _long, "origin", verbose=False)
        check("rhythm: a rewrite that fixes the tail but not the median is rejected",
              not _i4["applied"] and "median" in (_i4.get("reason") or ""), str(_i4))
        check("rhythm: the rejection reason is recorded, not just printed",
              bool(_i4.get("reason")), str(list(_i4)))
        def _halve(sentence, cut=7):
            """Split a sentence at a word boundary: same words, same order, no loss."""
            w = sentence.split()
            return " ".join(w[:cut]) + ". " + " ".join(w[cut:])

        _split_all = ". ".join(_halve(s) for s in split_sentences(_long)) + "."
        _o5, _i5 = rhythm_pass(_RhythmStub(_split_all), _long, "origin", verbose=False)
        check("rhythm: the median-moving fixture keeps every fact",
              protected_tokens(_long) <= protected_tokens(_split_all))
        check("rhythm: a rewrite that moves the median is accepted",
              _i5["applied"]
              and rhythm_stats(_o5)["median"] < rhythm_stats(_long)["median"], str(_i5))
    finally:
        globals()["split_long_sentences"] = _real_split

    # The sentence law must not drift from the material it imitates. The mined
    # transcripts are local-only, so this re-measures them when they are present and
    # says so when they are not, rather than asserting a number nobody can check.
    _tr = HERE / "vibe_media" / "_transcripts"
    _tr_files = sorted(_tr.glob("*.txt")) if _tr.is_dir() else []
    if _tr_files:
        _rlens: list = []
        for _rp in _tr_files:
            _rlens += sentence_lengths(_rp.read_text(encoding="utf-8", errors="replace"))
        _rmed = statistics.median(_rlens)
        _ru7 = sum(1 for n in _rlens if n < RHYTHM_SOFT_MIN) / len(_rlens) * 100
        _ro20 = sum(1 for n in _rlens if n > RHYTHM_HARD_MAX) / len(_rlens) * 100
        check("reference: the measured median still matches the law's target",
              abs(_rmed - REFERENCE_MEDIAN) <= 1, f"measured {_rmed}")
        check("reference: the under-7 share still matches the law",
              abs(_ru7 - REFERENCE_PCT_UNDER_7) <= 5, f"measured {_ru7:.1f}%")
        check("reference: the over-20 share still matches the law",
              abs(_ro20 - REFERENCE_PCT_OVER_20) <= 4, f"measured {_ro20:.1f}%")
        check("reference: the measured sentence count matches the brief's claim",
              abs(len(_rlens) - REFERENCE_SENTENCES) <= 20, f"measured {len(_rlens)}")
    else:
        check("reference: transcripts absent (local-only), reference checks skipped", True)
    # The critic is the publishable gate, so it must judge rhythm by the measured
    # standard. It did not, and marked the best-matching draft not publishable for
    # one allowed long sentence.
    _cb = critic_rhythm_brief()
    check("critic: the prompt states a long sentence is not a violation by itself",
          "NOT a violation on its own" in _cb, _cb[:120])
    check("critic: the prompt carries the measured ceiling and long-share",
          str(REFERENCE_ABSURD) in _cb and str(REFERENCE_PCT_OVER_20) in _cb,
          f"{REFERENCE_ABSURD} / {REFERENCE_PCT_OVER_20}")
    check("critic: the prompt names the uniform-medium failure mode",
          "Uniformly medium" in _cb)
    check("critic: the brief is derived from the constants, not typed in",
          f"{REFERENCE_MEDIAN} words or fewer" in _cb
          and str(REFERENCE_SENTENCES) in _cb)
    _cprem = {"archetype": "corporate_injustice", "world": "a market stall row",
              "narrator_role": "a night-shift supervisor", "villain": "a step-parent",
              "injustice": "paid under the table", "stakes": "the family business",
              "vindication": "a cost that came back"}
    _csys = critic_prompts(ARCHETYPES["corporate_injustice"],
                           {"narrator": {"name": "Ana"}}, "text.", _cprem, _card)[0]
    check("critic: the rhythm standard reaches the critic prompt",
          _cb in _csys)
    # --plan must preview the premise the run will actually build. It did not,
    # because the staged ledger dropped wheel_counts - so this is the check that
    # would have caught it before a wasted preview.
    _wl = {"used_premises": [], "archetype_counts": {},
           "wheel_counts": {"world": {WORLD[0]: 2}}}
    _p_plan = plan_premises(1, _wl, "corporate_injustice", 1234)[0]
    _p_run = build_premise("corporate_injustice", _wl, random.Random(1234))
    check("--plan previews the premise the run builds",
          premise_key(_p_plan) == premise_key(_p_run),
          "plan %s vs run %s" % (premise_key(_p_plan), premise_key(_p_run)))
    check("law: the rhythm pass targets the median the reference actually has",
          RHYTHM_TARGET_MEDIAN == REFERENCE_MEDIAN,
          f"target {RHYTHM_TARGET_MEDIAN} against reference {REFERENCE_MEDIAN}")
    check("law: the law names the measured median",
          f"median is {REFERENCE_MEDIAN} words" in SENTENCE_LAW, SENTENCE_LAW[:120])
    check("law: the old 7-14 band is gone",
          "7-14" not in SENTENCE_LAW and "Aim for 7" not in SENTENCE_LAW)
    check("law: a long sentence is no longer banned outright",
          "NEVER write a sentence longer than" not in SENTENCE_LAW)
    check("law: short sentences are no longer discouraged",
          "DO NOT CHOP" not in SENTENCE_LAW)
    # and the pass that enforces it must actually look at the median
    _ws = rhythm_stats(" ".join(["word"] * 15) + ". " + " ".join(["fine"] * 12) + ".")
    check("rhythm: a median-only problem is inside the ceiling test",
          _ws["pct_over_hard"] == 0.0 and _ws["median"] > RHYTHM_MEDIAN_CEILING, str(_ws))

    # the length guard: free when in range, one call when not, and it never trades a
    # fact for a word count
    class _LenStub:
        def __init__(self, reply):
            self.reply, self.n = reply, 0

        def chat(self, system, user, **kw):
            self.n += 1
            return self.reply

    _in_range = " ".join(f"word{i}" for i in range(ORIGIN_MIN_WORDS)) + "."
    _g0 = _LenStub("(must never be asked for)")
    _out0, _info0 = length_guard(_g0, _in_range, "t", verbose=False)
    check("length: no model call when already in range", _g0.n == 0, f"{_g0.n} calls")
    check("length: an in-range draft is returned untouched", _out0 == _in_range)

    _short = "I lost my job in March after eleven years. $4,200 a month gone."
    _g1 = _LenStub(_short)          # unchanged reply is still out of range
    _out1, _info1 = length_guard(_g1, _short, "t", verbose=False)
    check("length: a rewrite still out of range is rejected",
          _out1 == _short and not _info1["applied"], str(_info1))
    # Two attempts, not one - see length_guard(). The second is what knows how far
    # short the first came back, and one attempt is the measured reason most of the
    # accounts on disk miss a band the code calls hard.
    check("length: a draft that will not move buys two attempts, then stops",
          _g1.n == 2, f"{_g1.n} calls")
    check("length: and the failure is recorded, not filed as a note",
          _info1.get("failed") is True and _info1.get("short_by", 0) > 0, str(_info1))
    check("length: the report carries every attempt", len(_info1.get("tried") or []) == 2,
          str(_info1.get("tried")))
    _g1b = _LenStub(_short + " " + " ".join(f"detail{i}" for i in range(ORIGIN_MIN_WORDS)))
    _out1b, _info1b = length_guard(_g1b, _short, "t", verbose=False)
    check("length: a first attempt that lands stops the retry",
          _g1b.n == 1 and _info1b["applied"], f"{_g1b.n} calls")

    _good = _short + " " + " ".join(f"detail{i}" for i in range(ORIGIN_MIN_WORDS))
    _g2 = _LenStub(_good)
    _out2, _info2 = length_guard(_g2, _short, "t", verbose=False)
    check("length: an in-range lengthening is accepted",
          _info2["applied"] and _out2 == _good, str(_info2))

    _lossy = " ".join(f"filler{i}" for i in range(ORIGIN_MIN_WORDS + 20))
    _g3 = _LenStub(_lossy)
    _out3, _info3 = length_guard(_g3, _short, "t", verbose=False)
    check("length: a rewrite that drops a fact is rejected",
          _out3 == _short and not _info3["applied"], str(_info3))

    _over = " ".join(f"pad{i}" for i in range(ORIGIN_MAX_WORDS + 200))
    _g4 = _LenStub(_good)
    _out4, _info4 = length_guard(_g4, _over, "t", verbose=False)
    check("length: a long draft is trimmed back into range",
          _info4["applied"] and _out4 == _good, str(_info4))

    # the prompt the origin gets must state the same contract the guard enforces
    _origin_sys, _ = origin_prompts(_arch, _bible, _card)
    check("length: origin prompt states the contract it is held to",
          band_text("origin") in _origin_sys
          and "%d-%d words" % (ORIGIN_TARGET_MIN_WORDS, ORIGIN_MAX_WORDS) in _origin_sys
          and "4-14" not in _origin_sys)
    # The contract is stored in MINUTES and derived from the rate the audio is made at,
    # so these three numbers are the whole rule: 2:45 / 2:57 / 3:00 at 251 wpm.
    check("length: the contract is minutes, converted at the measured rate",
          words_in_minutes(2.75) == STORY_MIN_WORDS
          and words_in_minutes(3.0) == STORY_MAX_WORDS
          and words_in_minutes(2.95) == ORIGIN_TARGET_MIN_WORDS
          and (minutes_label(STORY_MIN_WORDS), minutes_label(ORIGIN_TARGET_MIN_WORDS),
               minutes_label(STORY_MAX_WORDS)) == ("2:45", "2:57", "3:00"),
          str((STORY_MIN_WORDS, ORIGIN_TARGET_MIN_WORDS, STORY_MAX_WORDS)))
    # The written story IS the three minutes, so the ceiling is pinned AT 3:00 worth of
    # words and not below it: the room the render needs is bought by the narration
    # reading slightly under the rate, not by writing a shorter story.
    check("length: the written story is the full three minutes",
          STORY_MAX_MINUTES == 3.0
          and minutes_label(STORY_MAX_WORDS) == "3:00"
          and STORY_MAX_WORDS == 753
          and ORIGIN_TARGET_MIN_WORDS > STORY_MIN_WORDS
          and ORIGIN_TARGET_MIN_WORDS < STORY_MAX_WORDS,
          str((STORY_MIN_MINUTES, STORY_MAX_MINUTES, minutes_label(STORY_MAX_WORDS))))
    check("length: and the narrator's usual landing sits inside it, not under the floor",
          ORIGIN_TARGET_MIN_MINUTES >= 2.9
          and minutes_label(ORIGIN_TARGET_MIN_WORDS) == "2:57",
          str((ORIGIN_TARGET_MIN_MINUTES, minutes_label(ORIGIN_TARGET_MIN_WORDS))))
    check("length: every account has a band, and the origin's target is the long one",
          word_band("origin") == word_band("villain") == word_band("bystander")
          == (STORY_MIN_WORDS, STORY_MAX_WORDS)
          and word_band("villain_pov") == word_band("bystander_pov")
          and ORIGIN_TARGET_MIN_WORDS > STORY_MIN_WORDS)
    # The guard has to read the band from the ACCOUNT, or the two POVs would silently
    # be held to the origin's contract.
    _gp = _LenStub(" ".join(f"w{i}" for i in range(STORY_MIN_WORDS - 40)))
    _op, _ip = length_guard(_gp, "short.", "villain_pov", verbose=False)
    check("length: the guard reads the band from the account tag",
          _ip["band"] == [STORY_MIN_WORDS, STORY_MAX_WORDS]
          and _ip["minutes"] == minutes_label(1), str(_ip))
    check("length: a draft far outside its band is rejected, not kept silently",
          _op == "short." and not _ip["applied"], str(_ip))
    check("length: the report says a short account is out of contract, with its time",
          "OUT OF CONTRACT" in length_brief({"words": 395}, "villain_pov")
          and "1:34" in length_brief({"words": 395}, "villain_pov"))
    check("length: a lean-but-complete origin is reported, not charged a call",
          "no call spent" in length_brief({"words": 695}, "origin")
          and "2:57" in length_brief({"words": 695}, "origin"))
    check("length: the POV prompts state the band they are held to",
          band_text("villain") in villain_pov_prompts({}, "draft", None)[0]
          and band_text("bystander") in bystander_pov_prompts({}, "draft", None, None)[0]
          and "400-600" not in villain_pov_prompts({}, "draft", None)[0]
          and "350-550" not in bystander_pov_prompts({}, "draft", None, None)[0])
    # The mined card carries a raw number of seconds that is LONGER than this
    # channel's ceiling, so it is governed instead of printed as an instruction.
    check("length: the mined card length is not printed as a bare instruction",
          "Typical length: 393" not in style_block({"length_seconds": 393})
          and "6:33" in style_block({"length_seconds": 393}),
          style_block({"length_seconds": 393}))

    # momentum rule: reaches the origin prompt and nowhere else
    check("flow: momentum rule reaches the origin prompt", "MOMENTUM" in _origin_sys)
    check("flow: origin prompt states a full arc with proportions",
          "HOOK" in _origin_sys and "CLIMAX" in _origin_sys
          and "60-85%" in _origin_sys and "LANDING" in _origin_sys)
    check("flow: the rule lives in the origin prompt only",
          "MOMENTUM" not in VOICE and "MOMENTUM" not in SAFETY
          and "MOMENTUM" not in villain_pov_prompts(_bible, "draft", None)[0]
          and "MOMENTUM" not in bystander_pov_prompts(_bible, "draft", None, None)[0])
    check("flow: the arc is not pushed into the side-character prompts",
          "60-85%" not in villain_pov_prompts(_bible, "draft", None)[0]
          and "60-85%" not in bystander_pov_prompts(_bible, "draft", None, None)[0])

    # the onlooker opens on what they watched, same as the narrator does
    check("hook: the onlooker's account opens on the wrong itself",
          "THE WRONG, FIRST" in bystander_pov_prompts(_bible, "draft", None, None)[0])
    check("hook: and that rule stays out of the offender's account",
          "THE WRONG, FIRST" not in villain_pov_prompts(_bible, "draft", None)[0])
    # A rule that only says "open on the offence" is the wording that already failed
    # 41 of 41 archived accounts. The prompt has to name the wrong it means, and in
    # the bible's own cast, or the writer can satisfy it with an abstraction again.
    _hook_sys = bystander_pov_prompts(
        {"villain": {"name": "Jade"}, "narrator": {"name": "Ethan"}},
        "draft", None, None, trait="called out for a missed delivery")[0]
    check("hook: the onlooker's prompt names the wrong it must open on",
          "'called out for a missed delivery'" in _hook_sys
          and "Jade doing it to\n  Ethan" in _hook_sys)

    # the audit itself has to catch filler and not punish concrete prose
    _fl = flow_stats("I found the email at 9pm on a Tuesday. "
                     "I found the email at 9pm on a Tuesday. "
                     "My manager denied it in front of eleven people.")
    check("flow: a restated sentence is caught", _fl["restated_sentences"] >= 1, str(_fl))
    check("flow: the restatement is quoted back",
          _fl["restated_examples"] and "email" in _fl["restated_examples"][0].lower())
    _fl2 = flow_stats("The invoice came to $4,200. Priya signed it on March 3 in front "
                      "of the whole team. The lift broke on the fourth floor and again "
                      "the next week.")
    check("flow: concrete prose is not flagged as restated",
          _fl2["restated_pct"] == 0.0, str(_fl2))
    check("flow: concrete anchors are counted", _fl2["anchored_pct"] >= 50.0, str(_fl2))
    check("flow: audit_text carries the flow numbers",
          "restated_pct" in audit_text("One. Two.") and
          "anchored_pct" in audit_text("One. Two."))

    # mechanical prose scrub: the defects the critic found by eye
    _sq = scrub_prose("Sofia posted a selfie, captioned \u201cMorning vibes!\u201d"
                      "\u201d\u201d\u201d. The flatmates laughed.")
    check("scrub: a tangled quote run collapses to one closing mark",
          "\u201d\u201d" not in _sq[0]
          and _sq[0].endswith("\u201cMorning vibes!\u201d The flatmates laughed."),
          repr(_sq))
    check("scrub: the run and the full stop it left behind are both counted",
          _sq[1]["quote_runs"] == 1 and _sq[1]["doubled_terminators"] == 1
          and _sq[1]["total"] == 2, repr(_sq))
    check("scrub: a quoted caption loses its dangling full stop entirely",
          "\u201d." not in scrub_prose("He captioned it \u201cMorning vibes!\u201d\u201d"
                                       "\u201d\u201d.")[0])
    _sc2 = scrub_prose("Ethan posted \u201cSofia\u2019s just sleepy,\u201d. Maya left.")
    check("scrub: a comma inside the quote hands the full stop to the quote",
          _sc2[0] == "Ethan posted “Sofia’s just sleepy.” Maya left."
          and _sc2[1]["doubled_terminators"] == 1, repr(_sc2))
    _sc2b = scrub_prose("She texted \u201cCan you come?\u201d. He said no.")
    check("scrub: a question mark does not keep the full stop after it",
          "?\u201d." not in _sc2b[0] and _sc2b[1]["doubled_terminators"] == 1,
          repr(_sc2b))
    _sc3 = scrub_prose("When I showed the spreadsheet to Ethan. And Maya, they posted "
                       "in the group.")
    check("scrub: a named list broken by a full stop is rejoined",
          _sc3[0].startswith("When I showed the spreadsheet to Ethan and Maya, they "
                             "posted"), repr(_sc3))
    _sc4 = scrub_prose("I had 112 logs, photos from June, receipts for the mat. "
                       "And cleaning supplies, and timestamps.")
    check("scrub: a comma list broken by a full stop is rejoined",
          "the mat, and cleaning supplies" in _sc4[0], repr(_sc4))
    check("scrub: a legitimate sentence opener on And is left alone",
          scrub_prose("I felt that rush of being in control. And that\u2019s how I kept "
                      "it all together.")[1]["total"] == 0)
    check("scrub: clean prose is not touched at all",
          scrub_prose("One sentence. Another sentence. And a third one.")[1]["total"] == 0)
    check("scrub: running it again changes nothing",
          scrub_prose(_sq[0])[0] == _sq[0] and scrub_prose(_sc3[0])[0] == _sc3[0]
          and scrub_prose(_sc4[0])[0] == _sc4[0])
    check("audit: the manifest carries the mechanical counters",
          "mech_defects" in audit_text("One. Two.")
          and audit_text("One. Two.")["mech_defects"] == 0)
    check("audit: a draft still carrying a quote run is counted",
          audit_text("He said \u201cstop\u201d\u201d. Then he left.")["mech_defects"] >= 1)

    # a full stop that cuts a sentence in half. The safe joiners refuse it, so
    # it has to be measured and handed to the brief - see stray_opener_stats().
    _so = audit_text("It started when I shot an email to Victor. And the school "
                     "board flagging a $45,000 mismatch on his invoice.")
    check("stray stop: a verbless participle clause after a full stop is caught",
          _so["stray_openers"] == 1, str(_so))
    check("stray stop: the brief hands over the boundary and the line before it",
          any("not a sentence" in i for i in repair_brief(_so, "origin"))
          and "school board" in " ".join(_so["stray_opener_examples"])
          and "Victor" in " ".join(_so["stray_opener_examples"]), str(_so))
    check("stray stop: it counts as a violation, so a repair that joins it is kept",
          violation_count(_so, "origin") >= 1)
    check("stray stop: the joined sentence is clean",
          audit_text("It started when I shot an email to Victor and the school "
                     "board flagged a $45,000 mismatch on his invoice.")
          ["stray_openers"] == 0)
    check("stray stop: a real And-opener with its own verb is not counted",
          audit_text("I felt that rush of being in control. And Victor still walks "
                     "around town bragging about his bonus.")["stray_openers"] == 0)
    check("stray stop: any tense-bearing word in the sentence clears it",
          audit_text("The log grew. And that Sofia left the tap running to mask "
                     "the sound of water dripping from the ceiling.")
          ["stray_openers"] == 0
          and audit_text("The steps were ours. But I still walk those steps in "
                         "the rain, hearing the whispers.")["stray_openers"] == 0)
    check("stray stop: a second real fragment is caught too",
          audit_text("The flat went quiet. And Noah scrolling on his laptop.")
          ["stray_openers"] == 1)
    check("stray stop: an in-band sentence opener is left out of the count",
          audit_text("One sentence. Another sentence.")["stray_openers"] == 0)

    # repairing a finished family in place. The plan is free; the invalidation must
    # name the failing pass, and must never drop the draft already paid for.
    import tempfile as _tmpmod
    _fr = _tmpmod.mkdtemp()
    try:
        _fd = Path(_fr)
        (_fd / "origin.md").write_text(
            "I kept the receipts in a drawer. It started when I shot an email to "
            "Victor. And the school board flagging a $45,000 mismatch on his invoice. "
            "I kept the receipt from the job. Victor denied it in front of everyone. "
            "What would you have done?", encoding="utf-8")
        (_fd / "bible.json").write_text("{}", encoding="utf-8")
        save_family_file(_fd, {"schema": RESUME_SCHEMA, "povs": [], "titles": False,
                               "done": ["bible", "origin", "origin:draft",
                                        "origin:length", "origin:rhythm",
                                        "origin:repair", "origin:arc", "critic"]})
        _plan = family_repair_plan(_fd)
        check("repair: the plan names the failing pass",
              "origin:repair" in _plan["checkpoints"], str(_plan["checkpoints"]))
        check("repair: and it hands over the reason, not just a flag",
              "not a sentence" in " ".join(_plan["accounts"]["origin"]["reasons"]),
              str(_plan["accounts"]["origin"]["reasons"]))
        check("repair: a pass that is NOT failing is not named",
              "origin:rhythm" not in _plan["checkpoints"], str(_plan["checkpoints"]))
        check("repair: the plan needs no model, so it scans the library for free",
              "gen" not in family_repair_plan.__code__.co_varnames)
        _dropped = invalidate_family_for_repair(_fd, _plan)
        _rec = read_family_file(_fd)
        check("repair: invalidation drops the failing pass and the stage flag",
              "origin" in _dropped and "origin:repair" in _dropped, str(_dropped))
        check("repair: but never the draft it already paid for",
              "origin:draft" not in _dropped
              and "origin:draft" in _rec["done"], str(_rec["done"]))
        check("repair: the stage still counts as on disk, so it is not bought again",
              stage_artefact_ok(_fd, "origin", _rec))
        # The length fallback still has to protect a folder that carries no record
        # at all - there, "is it on disk" has nothing else to go on.
        _bare = _fd / "villain_pov.md"
        _bare.write_text("Short. Not finished work.", encoding="utf-8")
        check("repair: an unrecorded short draft is still treated as unfinished",
              not stage_artefact_ok(_fd, "villain", {"done": []}))
        _bare.unlink()
        check("repair: the decision is written down, and the old record kept",
              bool((_rec.get("repair") or {}).get("dropped"))
              and (_fd / (RESUME_FILE + ".prerepair")).exists())
        # A folder backfilled from its name has no pass record at all, so the
        # partial path would run every pass it cannot see. The ones this plan just
        # proved are fine have to be recorded as done or they are paid for again.
        save_family_file(_fd, {"schema": RESUME_SCHEMA, "povs": [], "titles": False,
                               "done": ["bible", "origin", "critic"]})
        invalidate_family_for_repair(_fd, _plan)
        _rec2 = read_family_file(_fd)
        check("repair: a folder with no pass record is normalised, not re-run",
              "origin:repair" not in _rec2["done"]
              and _rec2["done"].count("origin:draft") == 1
              and "origin:rhythm" in _rec2["done"], str(_rec2["done"]))
    finally:
        import shutil as _shut
        _shut.rmtree(_fr, ignore_errors=True)

    # the lesson shapes that got past the first audit
    _adv = audit_text("The incident taught me to document everything from the start.")
    check("audit: 'taught me to' is caught as a stated lesson",
          _adv["advice_ending_present"], str(_adv["advice_ending_present"]))
    check("audit: 'looking back' is caught as a stated lesson",
          audit_text("Looking back, I would do it all again.")["advice_ending_present"])
    check("audit: 'i learned to' is caught as a stated lesson",
          audit_text("I learned to keep every receipt.")["advice_ending_present"])

    # reaction-only sentences carry no anchor and must be counted
    _rx = flow_stats("I felt the loss mounting and the deadline slipping. "
                     "The ticket number was 8421. "
                     "I could not believe what he said.")
    check("flow: reaction-only sentences are counted",
          _rx["reaction_only_sentences"] == 2, str(_rx))
    check("flow: a sentence with a real anchor is not called a reaction",
          flow_stats("I felt the invoice was wrong at $420.00.")["reaction_only_sentences"] == 0)
    check("flow: a spelled-out number is concrete, not a reaction",
          flow_stats("I was nineteen, working nights at the corner coffee shop.")
          ["reaction_only_sentences"] == 0)
    check("flow: a bare feeling still counts as a reaction",
          flow_stats("I felt the weight of every unpaid bill pressing down.")
          ["reaction_only_sentences"] == 1)

    # ---- filler: room described instead of a story told ----------------------
    _pad = ("The hall's clock ticked louder, marking each uncomfortable moment "
            "slowly. A distant car horn sounded, barely audible through the walls. "
            "The air grew colder, a draft slipping through the doorway. "
            "The microphone crackled. The scent of pine mingled with the stale "
            "perfume lingering.")
    _fst = filler_stats(_pad)
    check("filler: five sentences of room are all counted",
          _fst["filler_sentences"] == 5, str(_fst))
    check("filler: each one is quoted back, not just counted",
          len(_fst["filler_examples"]) == 5, str(_fst["filler_examples"]))
    check("filler: a person doing something is not filler",
          not filler_sentence("I put the keys on the table and Priya watched me."))
    check("filler: a thing happening is not filler, even with nobody in the sentence",
          not filler_sentence("The speaker hit the floor."))
    check("filler: a quoted line is not filler",
          not filler_sentence('The microphone crackled, and she said, "Again?"'))
    check("filler: a named person is not filler",
          not filler_sentence("Ethan's hands were shaking."))
    check("filler: the share is measured over the account's words",
          _fst["filler_pct"] > FILLER_MAX_PCT, str(_fst))
    _qf = filler_stats("I kept the receipt for Priya. " * 40
                       + "The hall's clock ticked louder.")
    check("filler: one room sentence inside a full account stays under the ceiling",
          _qf["filler_sentences"] == 1 and _qf["filler_pct"] <= FILLER_MAX_PCT, str(_qf))
    _fdelta = filler_added("I laughed at his toast.",
                           "I laughed at his toast. The hall's clock ticked louder.")
    check("filler: the room a rewrite added is counted",
          _fdelta["count"] == 1 and _fdelta["words"] == 5, str(_fdelta))
    check("filler: padding that was already there is not blamed on the rewrite",
          filler_added("The hall's clock ticked louder.",
                       "The hall's clock ticked louder. I sat down.")["count"] == 0)

    class _PadStub:
        def __init__(self, reply):
            self.reply, self.seen = reply, []

        def chat(self, system, user, **kw):
            self.seen.append(user)
            return self.reply

    _lo_o, _hi_o = word_band("origin")
    _draft = "I waited by the door for Priya. " * 20
    _n_ok = max(1, (_lo_o + 20 - 25) // 7)
    _cand = " ".join(["I waited by the door for Priya."] * _n_ok
                     + ["The hall's clock ticked louder."] * 5)
    check("filler: the padded rewrite used by the next two checks is in band",
          _lo_o <= len(_cand.split()) <= _hi_o, str(len(_cand.split())))
    _ps = _PadStub(_cand)
    _kept, _pinfo = _length_guard_once(_ps, _draft, "origin", verbose=False)
    check("filler: a lengthening rewrite that pads the room is refused",
          _kept == _draft and "room, not story" in (_pinfo.get("reason") or ""),
          str(_pinfo.get("reason")))
    _ps2 = _PadStub(_cand)
    length_guard(_ps2, _draft, "origin", verbose=False, attempts=2)
    check("filler: the retry quotes the padding it has to remove",
          any("PADDED" in u and "clock ticked" in u for u in _ps2.seen),
          "no padded note in the brief")
    _mf = measure_filler({"origin": "I waited by the door. " * 100,
                          "villain_pov": _pad}, ["origin", "villain_pov"])
    check("filler: the gate names the padded account and only that one",
          _mf["missed"] == ["villain_pov"], str(_mf["missed"]))

    # ---- commentary: the half of the padding problem filler_stats() cannot see ----
    check("commentary: an opinion with nothing checkable in it is counted",
          commentary_sentence("I thought I was protecting the event from awkward "
                              "silence."))
    check("commentary: a five-word admission is a beat, not commentary",
          not commentary_sentence("I was wrong about that."))
    check("commentary: a number makes it a fact, not an opinion",
          not commentary_sentence("I thought the fee was $420 and I said so."))
    check("commentary: a named person makes it a fact",
          not commentary_sentence("I believed Priya would call me back."))
    _cst = commentary_stats("I thought I was protecting the event. I believed I was "
                            "the high-road person. I paid $420 on Friday.")
    check("commentary: the share is measured over the account's sentences",
          _cst["commentary_sentences"] == 2 and _cst["commentary_pct"] > 60,
          str(_cst))
    _mc = measure_commentary(
        {"origin": "I paid $420 on Friday. " * 12,
         "villain_pov": "I thought I was protecting the event. I believed I was the "
                        "high-road person. " * 4}, ["origin", "villain_pov"])
    check("commentary: the gate names the account that leans on it, and only that one",
          _mc["missed"] == ["villain_pov"], str(_mc["missed"]))
    _cw = {"commentary_pct": COMMENTARY_MAX_PCT + 1.0,
           "commentary_examples": ["I thought I was protecting the event."]}
    _crb = repair_brief(_cw, "villain")
    check("commentary: the repair brief says to state a fact or cut, not to replace "
          "it with another opinion",
          any("thinking out loud" in i and "another opinion" in i for i in _crb),
          str(_crb)[:300])

    # ---- continuity: one premise, several accounts, one set of facts ----
    class _ContStub:
        def __init__(self, reply):
            self.reply, self.tags = reply, []

        def chat_json(self, system, user, **kw):
            self.tags.append(kw.get("tag"))
            return self.reply

    # The shared filler here used to be "I paid the $420 myself." - a first-person
    # sentence of the narrator's, repeated inside the offender's account. That is a
    # contradiction in its own right (two people cannot both have paid it), and the
    # deterministic count below says so, so the fixtures no longer share one.
    _canon = "I lost the deposit on the flat in March. Priya fired me on Monday."
    _sib = "I paid the $420 myself. I fired Priya on Monday."
    _cc = _ContStub({"contradictions": [
        {"quote": "I fired Priya on Monday.", "why": "A says Priya did the firing"},
        {"quote": "I never met Priya.", "why": "not in the account at all"}]})
    _cres = continuity_audit(_cc, {"origin": _canon, "villain_pov": _sib},
                             verbose=False)
    check("continuity: a quote that is really in the account is counted",
          len(_cres["accounts"]["villain_pov"]["contradictions"]) == 1, str(_cres))
    check("continuity: a quote the model invented is dropped, not counted",
          _cres["accounts"]["villain_pov"]["unverified"] == ["I never met Priya."],
          str(_cres["accounts"]["villain_pov"]["unverified"]))
    check("continuity: one real contradiction misses the family",
          _cres["ok"] is False and _cres["missed"] == ["villain_pov"], str(_cres))
    _clean = _ContStub({"contradictions": []})
    _cleanres = continuity_audit(_clean, {"origin": _canon, "villain_pov": _sib},
                                 verbose=False)
    # A clean reading is a sample: the same untouched draft was flagged 5, then 3, then
    # 7 times on 2026-10-24, so "nothing found" once is not a clean family.
    check("continuity: a clean family is audited twice before it passes",
          _cleanres["ok"] is True and _cleanres["passes"] == 2
          and _clean.tags == ["villain_pov:continuity", "villain_pov:continuity"],
          str(_clean.tags))
    _dirty = _ContStub({"contradictions": [
        {"quote": "I fired Priya on Monday.", "why": "A says Priya did the firing"}]})
    _dirtyres = continuity_audit(_dirty, {"origin": _canon, "villain_pov": _sib},
                                 verbose=False)
    check("continuity: a dirty reading is acted on at once, not confirmed",
          _dirtyres["ok"] is False and _dirtyres["passes"] == 1
          and _dirty.tags == ["villain_pov:continuity"], str(_dirty.tags))

    class _ContAgreeThenDiffer:
        """Clean on the first audit, one contradiction on the confirming audit."""

        def __init__(self):
            self.tags = []
            self.replies = [{"contradictions": []},
                            {"contradictions": [
                                {"quote": "I fired Priya on Monday.",
                                 "why": "A says Priya did the firing"}]}]

        def chat_json(self, system, user, **kw):
            self.tags.append(kw.get("tag"))
            return (self.replies.pop(0) if self.replies
                    else {"contradictions": []})

    _split = _ContAgreeThenDiffer()
    _splitres = continuity_audit(_split, {"origin": _canon, "villain_pov": _sib},
                                 verbose=False)
    check("continuity: one clean audit is not a clean family",
          _splitres["ok"] is False and _splitres["disagreed"] is True
          and _splitres["passes"] == 2
          and len(_splitres["accounts"]["villain_pov"]["contradictions"]) == 1,
          str(_splitres)[:220])
    check("continuity: the disagreeing audit's contradictions are the verdict",
          _splitres["missed"] == ["villain_pov"]
          and _splitres["accounts"]["villain_pov"]["contradictions"][0]["quote"]
          == "I fired Priya on Monday.", str(_splitres.get("missed")))
    _solo = _ContStub({"contradictions": [{"quote": "x", "why": "y"}]})
    _solo_res = continuity_audit(_solo, {"origin": _canon}, verbose=False)
    check("continuity: one account is not paid for to compare with itself",
          _solo_res["ok"] and _solo.tags == [] and "skipped" in _solo_res, str(_solo_res))

    class _ContFail:
        def chat_json(self, system, user, **kw):
            raise ValueError("reply was not JSON")

    _cf = continuity_audit(_ContFail(), {"origin": _canon, "villain_pov": _sib},
                           verbose=False)
    check("continuity: a call that fails is reported as unchecked, and neither "
          "passes nor blocks",
          _cf["ok"] is True and "error" in _cf["accounts"]["villain_pov"]
          and _cf["accounts"]["villain_pov"]["contradictions"] == [], str(_cf))

    class _ContFailCounted:
        def __init__(self):
            self.calls = 0

        def chat_json(self, system, user, **kw):
            self.calls += 1
            raise ValueError("reply was not JSON")

    _cfc = _ContFailCounted()
    _cfcres = continuity_audit(_cfc, {"origin": _canon, "villain_pov": _sib},
                               verbose=False)
    # A pass that answers with eight sentences has to have all eight counted: the
    # repair can only give back what the audit names, so a code-side cap here would
    # silently turn "twelve thefts" into "four".
    class _ManyStub:
        def __init__(self, reply):
            self.reply = reply
            self.budgets = []

        def chat_json(self, system, user, **kw):
            self.budgets.append(kw.get("max_tokens"))
            return self.reply

    _many = " ".join("I drove the van at %d." % h for h in range(1, 9))
    _eight = _ManyStub({"contradictions": [
        {"quote": "I drove the van at %d." % h, "why": "the van was Ethan's"}
        for h in range(1, 9)]})
    _eightres = continuity_audit(_eight, {"origin": _canon, "villain_pov": _many},
                                 verbose=False)
    check("continuity: a pass that lists eight thefts has all eight counted",
          len(_eightres["accounts"]["villain_pov"]["contradictions"]) == 8
          and _eightres["ok"] is False, str(_eightres["accounts"])[:200])

    # ---- ownership: the count that does not need a model ----
    # The audit is a sample; a sentence copied out of the narrator's account is not. This
    # is the number a fixture is planted against and a repair is measured to zero on, so
    # what matters is that it does not move and that it cannot be talked out of a copy.
    _own_copy = "I paid the whole deposit myself at the counter."
    _own_texts = {"origin": _own_copy + " The room went quiet at nine. "
                            "I lost the deposit on the flat in March.",
                  "villain_pov": _own_copy + " The room went quiet at nine. "
                                 "I kept the mood light."}
    _own = continuity_ownership(_own_texts)
    check("ownership: a narrator-only sentence held verbatim is one theft",
          _own["total"] == 1 and _own["ok"] is False
          and _own["accounts"]["villain_pov"]["sentences"][0]["quote"]
          == _own_copy, str(_own)[:240])
    check("ownership: only first-person sentences of A are owned",
          _own["narrator_owned"] == 2 and all(
              "room went quiet" not in h["quote"]
              for h in _own["accounts"]["villain_pov"]["sentences"]), str(_own)[:240])
    check("ownership: the same text always gives the same number",
          continuity_ownership(_own_texts) == _own)
    check("ownership: a paraphrase is not a copy, so it is not counted",
          continuity_ownership({"origin": "I lost the deposit on the flat in March.",
                                "villain_pov": "The deposit was gone by March and I "
                                               "paid for it."})["total"] == 0)
    check("ownership: a copy kept inside a longer sentence still counts",
          continuity_ownership({"origin": "I lost the deposit on the flat in March.",
                                "villain_pov": "He said I lost the deposit on the flat "
                                               "in March, and I nodded."})["total"] == 1)
    check("ownership: a short phrase is not treated as a fact",
          continuity_ownership({"origin": "I left.",
                                "villain_pov": "I left."})["total"] == 0)
    check("ownership: a five-word coincidence is not a theft either",
          continuity_ownership({"origin": "I handed her the folder.",
                                "villain_pov": "I handed her the folder."})["total"] == 0)
    check("ownership: zero copies is a verdict, not a sample",
          continuity_ownership({"origin": "I lost the deposit on the flat in March.",
                                "villain_pov": "The van was in my name."})["ok"] is True)
    check("ownership: one account has nothing to own anything against",
          continuity_ownership({"villain_pov": _own_copy})["skipped"] != "")
    _ownclean = _ContStub({"contradictions": []})
    _ownres = continuity_audit(_ownclean, _own_texts, verbose=False)
    check("ownership: an empty audit reply cannot clear a verbatim copy",
          _ownres["ok"] is False and _ownres["passes"] == 1
          and _ownres["ownership"]["total"] == 1, str(_ownres)[:240])
    check("ownership: the copied sentence reaches the repair as a contradiction",
          [c["quote"] for c in _ownres["accounts"]["villain_pov"]["contradictions"]]
          == [_own_copy], str(_ownres["accounts"])[:240])
    _owndupe = _ContStub({"contradictions": [{"quote": _own_copy,
                                              "why": "we cannot both have paid"}]})
    _ownedres = continuity_audit(_owndupe, _own_texts, verbose=False)
    check("ownership: a sentence the model also names is counted once",
          len(_ownedres["accounts"]["villain_pov"]["contradictions"]) == 1,
          str(_ownedres["accounts"])[:240])
    check("ownership: the count is printed in the words of the report",
          any("word for word" in l for l in ownership_brief(_ownres["ownership"])),
          str(ownership_brief(_ownres["ownership"]))[:200])

    # The family's one closing question (spec 4.4) is a line BOTH accounts are
    # required to say. Counted as a theft it is a copy no repair can give back, which
    # is what held a shipped family at 1 forever on 2026-10-28.
    _q = "What would you do if you were in my shoes?"
    _shared = {"origin": "I lost the whole deposit on the flat in March. " + _q,
               "villain_pov": "I kept the ledger on my desk that afternoon. " + _q}
    _shared_own = continuity_ownership(_shared)
    check("ownership: the family's closing question is shared, not stolen",
          _shared_own["total"] == 0 and _shared_own["ok"] is True
          and _shared_own["exempt"] == 1
          and _shared_own["shared_closer"] == _q, str(_shared_own)[:300])
    _mid = {"origin": "Did I owe my sister an explanation for the money? "
                       "I kept the receipt in my coat and said nothing all evening. "
                       "Was there anything left for me to sign that night?",
            "villain_pov": "Did I owe my sister an explanation for the money? "
                           "I kept the receipt in my coat and said nothing all evening. "
                           "Was there anything left for me to sign that night?"}
    _mid_own = continuity_ownership(_mid)
    check("ownership: only the closer is exempt - a copied question still counts",
          _mid_own["total"] == 2 and _mid_own["exempt"] == 1, str(_mid_own)[:300])
    _flat = {"origin": "I lost the deposit on the flat in March. "
                       "The room went quiet at nine.",
             "villain_pov": "I lost the deposit on the flat in March. " + _q}
    _flat_own = continuity_ownership(_flat)
    check("ownership: a flat close shares nothing, so nothing is exempt",
          _flat_own["shared_closer"] == "" and _flat_own["exempt"] == 0
          and _flat_own["total"] == 1, str(_flat_own)[:300])
    _qstub = _ContStub({"contradictions": [{"quote": _q, "why": "same ending"}]})
    _qres = continuity_audit(_qstub, _shared, verbose=False)
    check("ownership: an audit naming the shared question does not dirty the family",
          _qres["ok"] is True and _qres["shared_dropped"] == 1
          and _qres["accounts"]["villain_pov"]["contradictions"] == [],
          str(_qres)[:300])

    # ---- claims: the same fact in other words ----
    # The copy count reads zero on a paraphrase, and on 2026-10-30 that let a rewrite
    # onto disk that had said four of the narrator's losses again in its own voice. The
    # claim count is the other deterministic number: what a sentence carries, not how it
    # is spelled.
    _cpay = {"origin": "I didn't get a paycheck for that month.",
             "villain_pov": "My paycheck was missing that month."}
    _cpayres = continuity_claims(_cpay)
    check("claims: a paraphrase of the narrator's fact is counted",
          _cpayres["total"] == 1 and _cpayres["ok"] is False
          and continuity_ownership(_cpay)["total"] == 0, str(_cpayres)[:260])
    # The reported words are the anchors themselves, so a bucket word reports as the
    # bucket: "paycheck" reads as "wages" since 2026-10-30, and the other shared word is
    # still printed beside it.
    check("claims: the count says which words it was holding",
          sorted(_cpayres["accounts"]["villain_pov"]["claims"][0]
                 ["shared"]["stems"]) == ["month", "wages"],
          str(_cpayres["accounts"])[:240])
    check("claims: the same text always gives the same number",
          continuity_claims(_cpay) == _cpayres)
    check("claims: giving the fact back reads zero",
          continuity_claims({"origin": "I didn't get a paycheck for that month.",
                             "villain_pov": "I watched Aiden hand the cheque to "
                                            "payroll."})["total"] == 0)
    check("claims: a sentence with no first person is not a claim",
          continuity_claims({"origin": "I didn't get a paycheck for that month.",
                             "villain_pov": "The paycheck was missing that month."})
          ["total"] == 0)
    _cwit = continuity_claims({"origin": "I lost the deposit on the flat in March.",
                               "villain_pov": "I watched him lose the deposit on the "
                                              "flat in March."})
    check("claims: watching the narrator is not claiming his life",
          _cwit["total"] == 0 and _cwit["witnessed"] == 1, str(_cwit)[:220])
    check("claims: a copy is the ownership count, not also a claim",
          continuity_claims({"origin": "I lost the deposit on the flat in March.",
                             "villain_pov": "I lost the deposit on the flat in March."})
          ["total"] == 0)
    check("claims: names and the verb are the same claim in either order",
          continuity_claims({"origin": "Priya fired me on Monday.",
                             "villain_pov": "I fired Priya on Monday."})["total"] == 1)
    check("claims: two short words in common are a phrase, not a fact",
          continuity_claims({"origin": "I didn't just walk away that night.",
                             "villain_pov": "I didn't just walk away."})["total"] == 0)
    _cquote = continuity_claims({"origin": "I said, \u201cI\u2019m owed $1,200 for "
                                           "three months.\u201d",
                                 "villain_pov": "I said, \u201cI\u2019m owed the "
                                                "$1,200 for three months flat.\u201d"})
    check("claims: the same quoted line in both voices is not a claim",
          _cquote["total"] == 0 and _cquote["quoted"] == 1, str(_cquote)[:220])
    check("claims: reported speech without quotation marks is still a claim",
          continuity_claims({"origin": "I was owed $1,200 for three months.",
                             "villain_pov": "I told Ms. Santos the $1,200 for three "
                                            "months was mine."})["total"] == 1)
    check("claims: a fact about somebody else is a report, not a claim",
          continuity_claims({"origin": "I was owed $1,200 for three months.",
                             "villain_pov": "I didn't know he was owed $1,200."})
          ["total"] == 0)
    check("claims: a shared name alone is not the same claim",
          continuity_claims({"origin": "Priya fired me on Monday.",
                             "villain_pov": "I handed Priya the keys on Monday."})
          ["total"] == 0)
    check("claims: a figure alone is not the claim - the content word has to agree",
          continuity_claims({"origin": "I owed $400 to the landlord.",
                             "villain_pov": "My balance sat at $400."})["total"] == 0)
    check("claims: a figure with the same content word is the claim",
          continuity_claims({"origin": "I owed $400 to the landlord.",
                             "villain_pov": "The $400 I owed the landlord was gone."})
          ["total"] == 1)
    _cclose = continuity_claims(_shared)
    check("claims: the family's closing question is not a claim",
          _cclose["total"] == 0 and _cclose["exempt"] == 1, str(_cclose)[:220])
    check("claims: the count is printed in the words of the report",
          any("in other words" in l for l in claims_brief(_cpayres)),
          str(claims_brief(_cpayres))[:200])
    # A rewrite that swaps one word for another is the same fact twice. The count used to
    # read "paycheck" and "wages" as two different things and wave the swap through; the
    # small bucket table in `_CLAIM_SYNONYMS` is what puts them back together.
    _csyn = continuity_claims({"origin": "I didn't get a paycheck for that month.",
                              "villain_pov": "My wages were unpaid that month."})
    check("claims: the money called wages is the same money as the paycheck",
          _csyn["total"] == 1 and continuity_ownership(
              {"origin": "I didn't get a paycheck for that month.",
               "villain_pov": "My wages were unpaid that month."})["total"] == 0,
          str(_csyn)[:240])
    check("claims: sacked and fired put the speaker out of the same job",
          continuity_claims({"origin": "Priya fired me on Monday.",
                             "villain_pov": "I was sacked by Priya on Monday."})
          ["total"] == 1)
    check("claims: a bucket word on its own does not make the fact",
          continuity_claims({"origin": "I kept the deposit on the flat in March.",
                             "villain_pov": "I missed the bus in March."})
          ["total"] == 0)
    check("claims: the buckets never change a count between two runs",
          continuity_claims(_cpay) == _cpayres)

    # ---- zero words: the same loss, in none of the same words ----
    # A rewrite can drop every word the count reads. On 2026-10-31 four designs for
    # catching that were measured over the 45 shipped families and read by hand; the
    # first three paired up strangers (79, 40 and 14 hits, at most two of them real).
    # What held is the loss PLUS the figure or name it kept: the amount is the fact.
    check("zero words: the loss a sentence is about is read, not guessed",
          claim_loss("I didn't get a paycheck for that month.") == "wages_unpaid"
          and claim_loss("The money never arrived.") == "wages_unpaid"
          and claim_loss("Priya fired me on Monday.") == "job_lost"
          and claim_loss("I lost the deposit on the flat in March.")
          == "deposit_withheld",
          "%r %r %r" % (claim_loss("I didn't get a paycheck for that month."),
                         claim_loss("The money never arrived."),
                         claim_loss("Priya fired me on Monday.")))
    check("zero words: a verb that is negated is not the loss it names",
          claim_loss("I never took a cent from that account.") == ""
          and claim_loss("I didn't think about who would have to pay.") == ""
          and claim_loss("I kept my contract.") == "",
          "%r %r" % (claim_loss("I never took a cent from that account."),
                      claim_loss("I didn't think about who would have to pay.")))
    _czny = continuity_claims({
        "origin": "I never got my $1,200 salary for that month.",
        "villain_pov": "I never received a cent of that $1,200."})
    check("zero words: one loss and one kept figure is the same fact with no word "
          "in common", _czny["total"] == 1 and _czny["ok"] is False
          and not _czny["accounts"]["villain_pov"]["claims"][0]["shared"]
          .get("stems"),
          str(_czny)[:300])
    check("zero words: the report says the words played no part",
          any("not one content word in common" in l
              for l in claims_brief(_czny)), str(claims_brief(_czny))[:240])
    _czposs = continuity_claims({
        "origin": "I didn't get a paycheck for that month.",
        "villain_pov": "I never saw the money."})
    check("zero words: one loss with no figure and no name is reported, never counted",
          _czposs["total"] == 0 and _czposs["ok"] is True
          and [p["loss"] for p in _czposs["possible"]] == ["wages_unpaid"],
          str(_czposs)[:300])
    check("zero words: a possible pair is printed as possible",
          any("not counted" in l for l in claims_brief(_czposs)),
          str(claims_brief(_czposs))[:240])
    check("zero words: two different losses are not the same fact",
          continuity_claims({"origin": "Priya fired me on Monday.",
                             "villain_pov": "$1,200 never reached me."})["total"] == 0)
    check("zero words: the same text gives the same count and the same candidates",
          continuity_claims({
              "origin": "I never got my $1,200 salary for that month.",
              "villain_pov": "I never received a cent of that $1,200."}) == _czny)

    check("continuity: an outage is not paid for with a confirming call",
          _cfcres["passes"] == 1 and _cfc.calls == 1, "%d call(s)" % _cfc.calls)
    _csys, _cusr = continuity_prompts(_canon, "origin", "villain_pov", _sib)
    # One to three thefts per pass is what the audit returned on 2026-10-24, and it cost
    # three rounds to clear four of them. The brief now walks the account sentence by
    # sentence and says out loud that stopping early is a failed audit.
    check("continuity: the brief walks every sentence instead of the clearest few",
          "EVERY sentence" in _csys and "ONE SENTENCE AT A TIME" in _csys
          and "failed audit" in _csys and "do not stop" in _cusr
          and "EVERY sentence" in _cusr, (_csys + " || " + _cusr)[:300])
    check("continuity: the brief hands over both accounts and demands exact quotes",
          _canon in _cusr and _sib in _cusr and "EXACTLY" in _csys
          and "empty list" in _csys, _csys[:160])
    _ccl = _ContStub({"contradictions": [
        {"quote": "I fired Priya on Monday.", "why": "wrong person"}]})
    _cd = continuity_audit(_ccl, {"origin": _canon, "villain_pov": _sib},
                           verbose=False)
    check("continuity: the brief is printed with the quote and the reason",
          any("I fired Priya on Monday." in l for l in continuity_brief(_cd)),
          str(continuity_brief(_cd))[:200])

    # A capped list that does not say it is capped under-reports the family. The live
    # run of 2026-10-24 printed 4 lines for a draft flagged 7 times.
    _cmany = {"accounts": {"villain_pov": {"ok": False,
                                           "contradictions": [
                                               {"quote": "sentence %d." % i,
                                                "why": "w"} for i in range(7)]}}}
    _clines = continuity_brief(_cmany, limit=4)
    check("continuity: a capped brief says how many contradictions it did not print",
          len(_clines) == 5 and _clines[-1].endswith("3 more contradiction(s) not "
                                                     "printed"),
          str(_clines[-1]))
    _cfew = {"accounts": {"villain_pov": {"ok": False, "contradictions": [
        {"quote": "only one.", "why": "w"}]}}}
    check("continuity: a brief below the cap adds no padding line",
          len(continuity_brief(_cfew, limit=4)) == 1,
          str(continuity_brief(_cfew, limit=4)))

    _bid = {"villain": {"name": "Marco Alvarez"},
            "narrator": {"name": "Ethan Morales"}}
    _idn = continuity_identity(_bid, "villain_pov",
                               "Uncle Marco laughed. Ethan said nothing.")
    check("continuity: the brief names the speaker of B and every name A uses for him",
          "Ethan" in _idn and "Marco Alvarez" in _idn and "'Uncle Marco'" in _idn,
          _idn)
    check("continuity: a name A never uses is not offered to the model",
          "Aunt Marco" not in _idn and "Marco Alvarez is" not in _idn, _idn)
    check("continuity: the identity note is only for the offender's account",
          continuity_identity(_bid, "bystander_pov", "Uncle Marco laughed.") == "")
    check("continuity: no bible, no identity claim",
          continuity_identity(None, "villain_pov", "Uncle Marco laughed.") == "")

    # "Ms." is a title, not a name. Measured live on 2026-10-29: the note said "'Ms.'
    # is B", the model could not match the "Ms. Santos" in A's account to B, and it
    # flagged the offender for her own three acts, naming her as the owner each time.
    _hid = {"villain": {"name": "Ms. Santos"},
            "narrator": {"name": "Aiden Cruz"}}
    _hforms = continuity_name_forms(_hid, "Ms. Santos pointed at the clock.")
    check("continuity: an honorific is not treated as B's name",
          _hforms.get("first_villain") == "Santos"
          and "Ms." not in (_hforms.get("forms") or [])
          and "Ms. Santos" in (_hforms.get("forms") or []), str(_hforms))
    _hnote = continuity_identity(_hid, "villain_pov",
                                 "Ms. Santos pointed at the clock.")
    check("continuity: the honorific family is handed a note with a real name in it",
          "Santos is B" in _hnote and "Ms. is B" not in _hnote, _hnote[:220])

    # A reply that refutes itself: the quote is counted only when the reason names
    # somebody OTHER than B. The live run of 2026-10-29 flagged seven of the offender's
    # own acts, every one of them with "Ms. Santos" - B - written as the owner.
    _gbib = {"villain": {"name": "Ms. Santos"},
             "narrator": {"name": "Aiden Cruz"}}
    _gcanon = "Ms. Santos posted the reprimand on the board. Aiden kept his clipboard."
    _gsib = "I posted the reprimand. I filed it with Jordan Kim."
    _gstub = _ContStub({"contradictions": [
        {"quote": "I posted the reprimand.", "why": "Ms. Santos"},
        {"quote": "I filed it with Jordan Kim.", "why": "Jordan Kim"}]})
    _gres = _continuity_scan(_gstub, {"origin": _gcanon, "villain_pov": _gsib},
                             verbose=False, bible=_gbib)
    check("continuity: an act the audit's own reason gives to B is not a theft",
          [c["quote"] for c in _gres["accounts"]["villain_pov"]["contradictions"]]
          == ["I filed it with Jordan Kim."], str(_gres["accounts"]))
    check("continuity: the dropped self-claim is counted, not hidden",
          _gres.get("self_dropped") == 1, str(_gres.get("self_dropped")))
    check("continuity: a reason naming somebody else is still a contradiction",
          _gres["ok"] is False and _gres["missed"] == ["villain_pov"], str(_gres))
    _gboth = _ContStub({"contradictions": [
        {"quote": "I posted the reprimand.",
         "why": "Aiden posted it, then Ms. Santos signed it"}]})
    _gbothres = _continuity_scan(_gboth, {"origin": _gcanon, "villain_pov": _gsib},
                                 verbose=False, bible=_gbib)
    check("continuity: a reason naming the narrator too is kept, not waved through",
          _gbothres.get("self_dropped") in (0, None)
          and _gbothres["ok"] is False, str(_gbothres.get("accounts")))

    # An onlooker's account exists to retell what it watched, and the live run of
    # 2026-10-29 punished it for exactly that: 12 contradictions, four of them a shared
    # shift ("I clocked in at 8 AM and stayed until 5 PM") and a denial ("I never read
    # his email"). The permission is now in the brief, and it is scoped: the onlooker
    # is not told it may claim the act, and the offender is not told anything new.
    _wit = continuity_witness_brief("bystander_pov")
    check("continuity: the onlooker is told its account exists to retell what A did",
          "is what this account is for" in _wit and "watching is not owning" in _wit,
          _wit[:200])
    check("continuity: the onlooker is still refused the act, the loss and A's facts",
          "the act itself" in _wit and "the loss itself" in _wit
          and "a fact personal to A" in _wit, _wit[-220:])
    check("continuity: the witness note is only for the onlooker's account",
          continuity_witness_brief("villain_pov") == ""
          and continuity_witness_brief("origin") == "")
    check("continuity: the audit still names the fault it was told to find",
          "narrated in ACCOUNT B as happening to its own" in CONTINUITY_SYSTEM
          and "OWNERSHIP, not knowledge" in CONTINUITY_SYSTEM
          and "Watching is not owning" in CONTINUITY_SYSTEM, CONTINUITY_SYSTEM[:120])

    # The mechanism did not move: a claim really in the onlooker's account is still
    # counted. Only the brief changed, so this is what proves the change is a brief.
    _wcanon = ("I clocked in at eight and lost a month's pay over it. Priya fired me "
               "on Monday.")
    _wsib = "I watched Priya fire him on Monday. I lost that month's pay as well."
    _wstub = _ContStub({"contradictions": [
        {"quote": "I lost that month's pay as well.",
         "why": "A gives that loss to its narrator"}]})
    _wres = continuity_audit(_wstub, {"origin": _wcanon, "bystander_pov": _wsib},
                             verbose=False)
    check("continuity: a loss the onlooker claims as its own is still counted",
          _wres["ok"] is False
          and len(_wres["accounts"]["bystander_pov"]["contradictions"]) == 1,
          str(_wres.get("accounts")))
    _wsys, _wusr = continuity_repair_prompts(
        _wcanon, "origin", "bystander_pov", _wsib,
        [{"quote": "I lost that month's pay as well.",
          "why": "A gives that loss to its narrator"}])
    check("continuity repair: the onlooker's rewrite may report what it watched",
          "may REPORT what ACCOUNT A's narrator did" in _wsys
          and "things B may state" in _wusr, _wusr[:200])

    # ---- continuity repair: rewrite what was stolen, then check the rewrite ----
    class _ContPassStub:
        def __init__(self, audits, rewrite=""):
            self.audits = list(audits)
            self.rewrite = rewrite
            self.tags = []
            self.budgets = []                    # the max_tokens each audit was given

        def chat_json(self, system, user, **kw):
            self.tags.append(kw.get("tag"))
            self.budgets.append(kw.get("max_tokens"))
            # The last answer repeats, because a clean verdict is now confirmed by a
            # second audit of the same text - one reply per queue slot is not enough.
            return self.audits.pop(0) if len(self.audits) > 1 else self.audits[0]

        def chat(self, system, user, **kw):
            self.tags.append(kw.get("tag"))
            if isinstance(self.rewrite, list):       # one per round
                return self.rewrite.pop(0) if self.rewrite else ""
            return self.rewrite

    _pcanon = "I lost the deposit on the flat in March. Priya fired me on Monday."
    _psib = "I paid the caterer 300 on the day. I fired Priya on Monday."
    _flag = {"contradictions": [{"quote": "I fired Priya on Monday.",
                                 "why": "A says Priya did the firing"}]}
    _none = {"contradictions": []}
    _lo_v, _hi_v = word_band("villain_pov")
    # The window a SHORT fixture draft is held to: its own length, not the band it was
    # never forged at. Every fixture below starts from a two-sentence account, so this
    # is the limb that answers for them - exactly as it does for the shipped families.
    _pown = continuity_length_window("villain_pov", _psib)["own"]
    # Two sentences per rep, ten words, one of them carrying a number so the
    # commentary and filler gates stay quiet.
    _rcand = ("I paid the $420 myself. I moved the van at 6. "
              * ((_lo_v + 10) // 11))
    check("continuity repair: the fixture rewrite is inside the band",
          _lo_v <= len(_rcand.split()) <= _hi_v, str(len(_rcand.split())))

    _okstub = _ContPassStub([_flag, _none], _rcand)
    _ptexts, _pinfo = continuity_pass(_okstub, {"origin": _pcanon,
                                                "villain_pov": _psib}, verbose=False)
    check("continuity repair: a rewrite that clears the audit is kept",
          _pinfo["applied"] is True and _pinfo["ok"] is True
          and _ptexts["villain_pov"] == _rcand.strip(), str(_pinfo["repaired"]))
    check("continuity: the audit is given room for a full list, not one name",
          _okstub.budgets and all(b == 3600 for b in _okstub.budgets),
          str(_okstub.budgets))
    check("continuity repair: the repair is measured by a second audit, not trusted",
          _okstub.tags == ["villain_pov:continuity", "villain_pov:continuity-repair",
                           "villain_pov:continuity", "villain_pov:continuity"],
          str(_okstub.tags))
    check("continuity repair: a repair the audits call clean is confirmed, not assumed",
          _pinfo["passes"] == 2 and _pinfo["disagreed"] is False, str(_pinfo)[:200])
    check("continuity repair: the contradicting sentence is gone from the kept text",
          "I fired Priya" not in _ptexts["villain_pov"])
    check("continuity repair: the narrator's account is never rewritten",
          _ptexts["origin"] == _pcanon)

    # The objection to every live run so far: the audit is a sample, so "zero" was a
    # reading rather than a fact about the text. A copy counted from the text is handed
    # to the repair like any other contradiction, and the number on both sides of the
    # round is the one that cannot move.
    _ovstub = _ContPassStub([_none, _none], _rcand)
    _ovtexts, _ovinfo = continuity_pass(
        _ovstub, {"origin": _pcanon,
                  "villain_pov": "I lost the deposit on the flat in March. "
                                  "I kept the mood light at six."}, verbose=False)
    check("continuity repair: a copied sentence is given back, 1 -> 0 in the text",
          _ovinfo["applied"] is True and _ovinfo["ownership_before"] == 1
          and _ovinfo["ownership_after"] == 0
          and _ovtexts["villain_pov"] == _rcand.strip(), str(_ovinfo)[:260])
    check("continuity repair: the copy is counted even though the model said nothing",
          _ovinfo["before"] == 1, str(_ovinfo)[:200])

    # ---- the sentence budget: a repair substitutes, it does not add ----
    # The live run of 2026-10-25 gave back all four counted copies and wrote three
    # sentences the draft never had, so the confirming audit read those three as the
    # theft in new words and the whole rewrite was refused. The count never fell. A
    # replacement is allowed to be a sentence the draft never had - one for each
    # sentence it took out - and nothing more.
    _ip_draft = "I fired Priya on Monday. I took the van. I signed the lease."
    _ip_same = continuity_in_place(_ip_draft, _ip_draft)
    check("continuity budget: a rewrite that changes nothing adds no sentence",
          _ip_same["ok"] and _ip_same["count_added"] == 0
          and _ip_same["count_dropped"] == 0, str(_ip_same))
    _ip_one = continuity_in_place(
        "I fired Priya on Monday. I moved the van at 6. I signed the lease.",
        _ip_draft)
    check("continuity budget: one sentence in, one sentence out is in place",
          _ip_one["ok"] and _ip_one["added"] == ["I moved the van at 6."]
          and _ip_one["dropped"] == ["I took the van."], str(_ip_one))
    _ip_merge = continuity_in_place(
        "I refused the van and the lease on the 9th.", _ip_draft)
    check("continuity budget: merging two sentences into one invents nothing",
          _ip_merge["ok"] and _ip_merge["count_added"] == 1
          and _ip_merge["count_dropped"] == 3, str(_ip_merge))
    _ip_split = continuity_in_place(
        "I fired Priya on Monday. I moved the van at 6. It was on the 9th. "
        "I signed the lease.", _ip_draft)
    check("continuity budget: splitting one sentence into two is a sentence the "
          "draft never had",
          not _ip_split["ok"] and _ip_split["count_added"] == 2
          and _ip_split["count_dropped"] == 1
          and "It was on the 9th." in _ip_split["added"], str(_ip_split))
    _ip_extra = continuity_in_place(
        _ip_draft + " I kept the mood light at six.", _ip_draft)
    check("continuity budget: a sentence added to a kept account is over budget",
          not _ip_extra["ok"] and _ip_extra["dropped"] == []
          and _ip_extra["added"] == ["I kept the mood light at six."],
          str(_ip_extra))
    check("continuity budget: an unchanged repeated line is counted once",
          continuity_in_place("I paid the $420 myself. " * 40,
                              "I paid the $420 myself. " * 40)["count_dropped"] == 0)

    def _banded(seed: str) -> str:
        """A fixture account long enough to be a real draft, in the account's band."""
        out = seed.strip()
        while len(out.split()) < _lo_v + 5:
            out += " I paid the caterer 300 on the day."
        return out.strip()

    # The live shape exactly: a draft that holds one counted copy, a rewrite that gives
    # it back in place, and an audit that reads the replacement as the theft in new
    # words. Before this rule the audit won and the family stayed at 1; now the counted
    # copy decides, and the count falls.
    _livedraft = _banded("I lost the deposit on the flat in March. "
                         "I kept the mood light at six.")
    _livecand = _livedraft.replace("I lost the deposit on the flat in March.",
                                   "I paid the $420 myself.")
    check("continuity repair: the live fixture is in band and in place",
          _lo_v <= len(_livecand.split()) <= _hi_v
          and continuity_in_place(_livecand, _livedraft)["ok"],
          "%d words" % len(_livecand.split()))
    _livestub = _ContPassStub([_none, {"contradictions": [
        {"quote": "I paid the $420 myself.", "why": "restates the deposit"}]}],
        _livecand)
    _lvtexts, _lvinfo = continuity_pass(_livestub, {"origin": _pcanon,
                                                   "villain_pov": _livedraft},
                                       verbose=False)
    _lvrec = _lvinfo["repaired"]["villain_pov"]
    check("continuity repair: a counted copy given back is kept though the next audit "
          "names the replacement",
          _lvinfo["applied"] is True and _lvtexts["villain_pov"] == _livecand
          and _lvinfo["ownership_before"] == 1 and _lvinfo["ownership_after"] == 0
          and _lvrec["moved"] == ["I paid the $420 myself."], str(_lvrec)[:260])
    check("continuity repair: the kept rewrite says which count it moved",
          _lvrec["ownership_before"] == 1 and _lvrec["ownership_after"] == 0
          and _lvrec["in_place"] is True and _lvrec["reason"] == "",
          str(_lvrec)[:240])

    # The same rewrite plus the three invented sentences is what the live run actually
    # sent: over the sentence budget, so it is refused and the count stays where it was.
    _overcand = (_livecand + " I signed nothing on the 9th. I moved the van at 6. "
                 "I kept his keys.")
    _overstub = _ContPassStub([_none, {"contradictions": [
        {"quote": "I paid the $420 myself.", "why": "restates the deposit"}]}],
        _overcand)
    _ovtexts2, _ovinfo2 = continuity_pass(_overstub, {"origin": _pcanon,
                                                      "villain_pov": _livedraft},
                                          verbose=False)
    _ovrec2 = _ovinfo2["repaired"]["villain_pov"]
    check("continuity repair: a rewrite that invents sentences is refused, count and all",
          _ovinfo2["applied"] is False and _ovtexts2["villain_pov"] == _livedraft
          and _ovinfo2["ownership_after"] == 1, str(_ovrec2)[:240])
    check("continuity repair: the sentence-budget refusal names the sentences it added",
          len(_ovrec2["attempts"]) == 3
          and _ovrec2["reason"] == "the rewrite came back 3 sentence(s) longer than "
                                   "the draft"
          and _ovrec2["attempts"][0]["added"] == ["I paid the $420 myself.",
                                                    "I signed nothing on the 9th.",
                                                    "I moved the van at 6.",
                                                    "I kept his keys."],
          str(_ovrec2["attempts"])[:300])
    check("continuity repair: the budget refusal stops before the paid second audit",
          _overstub.tags == ["villain_pov:continuity", "villain_pov:continuity-repair",
                             "villain_pov:continuity-repair",
                             "villain_pov:continuity-repair"],
          str(_overstub.tags))
    check("continuity repair: a rewrite with no new sentence passes the budget",
          continuity_in_place(_livecand, _livedraft)["ok"]
          and not continuity_in_place(_overcand, _livedraft)["ok"],
          str(continuity_in_place(_overcand, _livedraft))[:200])

    _keptstub = _ContPassStub([_flag, _none], _rcand + " I fired Priya on Monday.")
    _ktexts, _kinfo = continuity_pass(_keptstub, {"origin": _pcanon,
                                                  "villain_pov": _psib}, verbose=False)
    check("continuity repair: a rewrite that keeps the flagged sentence is refused",
          _kinfo["applied"] is False
          and "flagged sentence" in (_kinfo["repaired"]["villain_pov"]["reason"] or ""),
          str(_kinfo["repaired"]))
    check("continuity repair: a refused rewrite leaves the draft in place",
          _ktexts["villain_pov"] == _psib)

    _shortstub = _ContPassStub([_flag], "I paid the $420 myself.")
    _stexts, _sinfo = continuity_pass(_shortstub, {"origin": _pcanon,
                                                   "villain_pov": _psib}, verbose=False)
    check("continuity repair: a rewrite nowhere near the draft's length is retried "
          "twice, then refused",
          _sinfo["applied"] is False
          and "out of the %d-%d window" % tuple(_pown)
          in _sinfo["repaired"]["villain_pov"]["reason"]
          and _shortstub.tags == ["villain_pov:continuity",
                                  "villain_pov:continuity-repair",
                                  "villain_pov:continuity-repair",
                                  "villain_pov:continuity-repair"]
          and len(_sinfo["repaired"]["villain_pov"]["attempts"]) == 3,
          str(_sinfo["repaired"]))

    # Two different refusals, then an answer that clears the gates. Pinned by the live
    # run of 2026-10-24: attempt 1 kept a flagged sentence, attempt 2 was 558 words,
    # and with only two attempts the rewrite was thrown away for having fixed the
    # theft it had been told about. The third attempt is the one that gets told why
    # the second failed.
    _ladderstub = _ContPassStub([_flag, _none],
                                [_rcand + " I fired Priya on Monday.",
                                 "I paid the $420 myself.",
                                 _rcand])
    _ltexts, _linfo = continuity_pass(_ladderstub, {"origin": _pcanon,
                                                    "villain_pov": _psib},
                                      verbose=False)
    check("continuity repair: a third attempt is spent on the length it was told about",
          _linfo["applied"] is True and _linfo["ok"] is True
          and _ltexts["villain_pov"] == _rcand.strip()
          and [a["reason"] for a in _linfo["repaired"]["villain_pov"]["attempts"]]
          == ["the rewrite still keeps 1 of 1 flagged sentence(s)",
              "out of the %d-%d window (level with the %d words it went out with)"
              % (_pown[0], _pown[1], len(_psib.split()))],
          str(_linfo["repaired"]))

    # A repair call that raised never produced a rewrite, so it cannot be a refused
    # rewrite. On 2026-10-23 APIConnectionError was reported as "refused" - as if the
    # model had written rubbish - and the CLI still exited 0.
    class _CallDies(_ContPassStub):
        def chat(self, system, user, **kw):
            self.tags.append(kw.get("tag"))
            raise ConnectionError("Connection error.")

    _deadstub = _CallDies([_flag])
    _dtexts, _dinfo = continuity_pass(_deadstub, {"origin": _pcanon,
                                                  "villain_pov": _psib},
                                      verbose=False)
    check("continuity repair: a call that dies is an error, not a refusal",
          _dinfo["applied"] is False and "ConnectionError" in str(_dinfo.get("error"))
          and "ConnectionError" in _dinfo["repaired"]["villain_pov"]["reason"],
          str(_dinfo.get("error")))
    check("continuity repair: a dead call leaves the draft in place",
          _dtexts["villain_pov"] == _psib)
    _dround, _droundinfo = continuity_repair_rounds(_CallDies([_flag]),
                                                    {"origin": _pcanon,
                                                     "villain_pov": _psib},
                                                    verbose=False)
    check("continuity rounds: the failed call is carried out of the round",
          "ConnectionError" in str(_droundinfo.get("error")) and _dround["villain_pov"] == _psib,
          str(_droundinfo.get("error")))

    # The second audit has to quote something really in the rewrite, or the quote
    # check drops it and the repair passes on a technicality.
    _flag2 = {"contradictions": [{"quote": "I moved the van at 6.",
                                  "why": "no longer B's to claim"}]}
    _stillstub = _ContPassStub([_flag, _flag2], _rcand)
    _xtexts, _xinfo = continuity_pass(_stillstub, {"origin": _pcanon,
                                                   "villain_pov": _psib}, verbose=False)
    # Since 2026-10-30 a rewrite the second audit still names is KEPT while the account
    # reads no worse - that quote is the rewrite's own paraphrase - and it is not
    # called clean, because one contradiction is still one contradiction.
    check("continuity repair: a rewrite the second audit still flags is kept, not clean",
          _xinfo["applied"] is True and _xinfo["ok"] is False
          and _xtexts["villain_pov"] == _rcand.strip()
          and _xinfo["after"] == 1, str(_xinfo["repaired"])[:240])
    check("continuity repair: the kept rewrite names the sentence still in place",
          _xinfo["repaired"]["villain_pov"]["still"] == ["I moved the van at 6."]
          and _xinfo["repaired"]["villain_pov"]["softened"] is True,
          str(_xinfo["repaired"]["villain_pov"].get("still")))
    check("continuity repair: a kept rewrite is not also parked as a candidate",
          _xinfo["candidates"] == {}, str(sorted(_xinfo["candidates"])))

    # The live run of 2026-10-23 reduced 4 contradictions to 1 and was kept, then a
    # second round went 4 -> 3 with three fresh steals: fewer is not fixed.
    _two = {"contradictions": [{"quote": "I fired Priya on Monday.", "why": "A says Priya"},
                               {"quote": "I paid the $420 myself.", "why": "A says Ethan"}]}
    _one = {"contradictions": [{"quote": "I moved the van at 6.", "why": "still borrowed"}]}
    _part = _ContPassStub([_two, _one], _rcand)
    _ptex, _pinf = continuity_pass(_part, {"origin": _pcanon, "villain_pov": _psib},
                                   verbose=False)
    check("continuity repair: a rewrite that reduces the count is kept",
          _pinf["applied"] is True and _ptex["villain_pov"] == _rcand.strip()
          and _pinf["repaired"]["villain_pov"]["after"] == 1
          and _pinf["ok"] is False, str(_pinf["repaired"]))

    # Moved, not repaired. Two of the draft's sentences are somebody else's; the
    # rewrite gives both back and takes a third in exchange. The count falls 2 -> 1,
    # and the family is no better off: "I kept his keys." is in the rewrite and was
    # never in the draft, so the borrowed life changed hands rather than going back.
    _twobefore = {"contradictions": [
        {"quote": "I fired Priya on Monday.", "why": "A says Priya did the firing"},
        {"quote": "I took the van.", "why": "the van was Ethan's"}]}
    _moveddraft = "I fired Priya on Monday. I took the van. I paid the $420 myself."
    _movedcand = _rcand + " I kept his keys."
    check("continuity repair: the moved fixture is in band and drops both thefts",
          _lo_v <= len(_movedcand.split()) <= _hi_v
          and "I fired Priya" not in _movedcand and "I took the van" not in _movedcand,
          str(len(_movedcand.split())))
    _mstub = _ContPassStub([_twobefore, {"contradictions": [
        {"quote": "I kept his keys.", "why": "the keys were Ethan's"}]}], _movedcand)
    _mtexts, _minfo = continuity_pass(_mstub, {"origin": _pcanon,
                                               "villain_pov": _moveddraft},
                                      verbose=False)
    _mrec = _minfo["repaired"]["villain_pov"]
    # ... and since 2026-10-30 that is a paraphrase kept, not a refusal: the account
    # reads 2 -> 1 and says the borrowed claim in its own words. Before this, an
    # account whose counted copies were already zero could never be repaired at all.
    check("continuity repair: a theft that moves into a new sentence is kept when no "
          "worse",
          _minfo["applied"] is True and _mtexts["villain_pov"] == _movedcand.strip()
          and _mrec["after"] == 1 and _mrec["moved"] == ["I kept his keys."],
          str(_mrec)[:220])
    check("continuity repair: the softened rewrite says the theft moved and stayed",
          _mrec["softened"] is True and "I kept his keys." in _mrec["still"]
          and _mrec["reason"] == "", str(_mrec.get("reason")))
    check("continuity repair: the softened rewrite is written, not parked",
          _minfo["candidates"] == {}, str(sorted(_minfo["candidates"])))

    # The churn is still stopped, and this is where that guard lives now: a rewrite that
    # moves the theft into a text that reads WORSE than the draft did is refused however
    # many sentences it replaced - the 4 -> 1 -> 3 of 2026-10-23, where every
    # "improvement" handed the borrowed event to a different sentence.
    _churndraft = "I paid the caterer 300 on the day. I fired Priya on Monday."
    _churncand = _rcand.strip()
    _churnbefore = {"contradictions": [
        {"quote": "I fired Priya on Monday.",
         "why": "A says Priya did the firing"}]}
    _churnafter = {"contradictions": [
        {"quote": "I paid the $420 myself.", "why": "restates the deposit"},
        {"quote": "I moved the van at 6.", "why": "the van was Priya's"}]}
    _cstub = _ContPassStub([_churnbefore, _churnafter], _churncand)
    _ctexts, _cinfo = continuity_pass(_cstub, {"origin": _pcanon,
                                               "villain_pov": _churndraft},
                                      verbose=False)
    _crec = _cinfo["repaired"]["villain_pov"]
    check("continuity repair: a rewrite that moves the theft and reads worse is refused",
          _cinfo["applied"] is False and _ctexts["villain_pov"] == _churndraft
          and _crec["after"] == 2
          and _crec["moved"] == ["I paid the $420 myself.", "I moved the van at 6."]
          and "reading worse" in (_crec["reason"] or ""), str(_crec)[:240])
    check("continuity repair: the worsening rewrite is kept for inspection only",
          _cinfo["candidates"].get("villain_pov") == _churncand,
          str(sorted(_cinfo["candidates"])))

    # The paraphrase, judged rather than guessed. The draft claims one of A's facts; the
    # rewrite gives the flagged sentence back and keeps that fact in its own words, and
    # the confirming audit reads no worse than the first did. Before 2026-10-30 that was
    # enough to be KEPT - which is how a rewrite that relocated four of the narrator's
    # losses onto disk kept its place. The claim count is the number that refuses it.
    _qc = "I didn't get a paycheck for that month."
    _qd = "I got my paycheck late that month. I took the van."
    _qpar = "My paycheck went missing that month. I kept his keys."
    _qgood = "I watched payroll hand him the cheque. I kept his keys."
    check("claims repair: the paraphrase fixture is in place and level with its draft",
          continuity_in_place(_qpar, _qd)["ok"]
          and continuity_in_place(_qgood, _qd)["ok"]
          and continuity_length_ok(continuity_length_window("villain_pov", _qd),
                                   len(_qpar.split()))
          and continuity_length_ok(continuity_length_window("villain_pov", _qd),
                                   len(_qgood.split())),
          "%d / %d" % (len(_qpar.split()), len(_qgood.split())))
    check("claims repair: the fixture keeps one claim and the rewrite keeps it too",
          continuity_claims({"origin": _qc, "villain_pov": _qd})["total"] == 1
          and continuity_claims({"origin": _qc, "villain_pov": _qpar})["total"] == 1,
          str(continuity_claims({"origin": _qc, "villain_pov": _qpar}))[:200])
    _qbefore = {"contradictions": [{"quote": "I took the van.",
                                    "why": "the van was Ethan's"}]}
    _qafter = {"contradictions": [{"quote": "I kept his keys.",
                                   "why": "the keys were Ethan's"}]}
    _qstub = _ContPassStub([_qbefore, _qafter], _qpar)
    _qtexts, _qinfo = continuity_pass(_qstub, {"origin": _qc, "villain_pov": _qd},
                                      verbose=False)
    _qrec = _qinfo["repaired"]["villain_pov"]
    check("claims repair: a paraphrase the audit reads no worse is refused",
          _qinfo["applied"] is False and _qtexts["villain_pov"] == _qd
          and "paraphrase is not a repair" in (_qrec["reason"] or ""), str(_qrec)[:260])
    check("claims repair: the refusal names the claim, not just the audit",
          _qrec["claims_before"] == 1 and _qrec["claims_after"] == 1
          and _qrec["still_claims"] == [_qc], str(_qrec)[:260])
    _qgoodstub = _ContPassStub([_qbefore, _qafter], _qgood)
    _qgtexts, _qginfo = continuity_pass(_qgoodstub, {"origin": _qc,
                                                     "villain_pov": _qd}, verbose=False)
    check("claims repair: giving the fact back is a repair, and the count says so",
          _qginfo["applied"] is True and _qgtexts["villain_pov"] == _qgood.strip()
          and _qginfo["repaired"]["villain_pov"]["claims_before"] == 1
          and _qginfo["repaired"]["villain_pov"]["claims_after"] == 0,
          str(_qginfo["repaired"])[:260])

    # A rewrite that takes a claim it was not given is refused before the second audit
    # is paid for, with the sentences named: the count is free, the call is not.
    _qc2 = ("I didn't get a paycheck for that month. Priya fired me on Monday.")
    _qcand2 = "I got my paycheck late that month. I fired Priya on Monday."
    check("claims repair: the growing fixture is in place",
          continuity_in_place(_qcand2, _qd)["ok"],
          str(continuity_in_place(_qcand2, _qd))[:200])
    _qgrow = _ContPassStub([_qbefore], _qcand2)
    _qgtexts, _qginfo = continuity_pass(_qgrow, {"origin": _qc2, "villain_pov": _qd},
                                       verbose=False)
    _qgrec = _qginfo["repaired"]["villain_pov"]
    check("claims repair: a rewrite that adds a claim is refused without an audit",
          _qginfo["applied"] is False and _qgtexts["villain_pov"] == _qd
          and len(_qgrec["attempts"]) == 3
          and "in other words" in _qgrec["reason"]
          and _qgrow.tags == ["villain_pov:continuity"] +
                             ["villain_pov:continuity-repair"] * 3,
          "%s %s" % (_qgrec["reason"], _qgrow.tags))
    check("claims repair: the refusal names the sentences it would not take",
          _qgrec["attempts"][0].get("claims") == [_qc2.split(". ")[1]],
          str(_qgrec["attempts"])[:240])

    # The same falling count is a repair when the survivor was already in the draft:
    # the draft of this fixture carries a fourth theft the first audit did not sample,
    # the rewrite leaves that sentence untouched, and the second audit finds it. It is
    # not a sentence the rewrite wrote, so it is progress rather than a move.
    _staydraft = ("I fired Priya on Monday. I took the van. I signed the lease.")
    _staycand = "I signed the lease. " + "I paid the $420 myself. " * 138
    check("continuity repair: the surviving-theft fixture is in band",
          _lo_v <= len(_staycand.split()) <= _hi_v, str(len(_staycand.split())))
    _sstay = _ContPassStub([_twobefore, {"contradictions": [
        {"quote": "I signed the lease.", "why": "the lease was Ethan's"}]}], _staycand)
    _staytexts, _stayinfo = continuity_pass(_sstay, {"origin": _pcanon,
                                                     "villain_pov": _staydraft},
                                            verbose=False)
    check("continuity repair: a survivor the draft already had is not a move",
          _stayinfo["applied"] is True
          and _stayinfo["repaired"]["villain_pov"]["moved"] == []
          and _staytexts["villain_pov"] == _staycand.strip(),
          str(_stayinfo["repaired"])[:220])

    # Most of them is a repair; most of them KEPT is not. On 2026-10-24 the live
    # rewrite gave back six thefts out of seven and kept the seventh, and the
    # all-or-nothing gate here threw the whole answer away: the count never fell, and
    # no number of rounds could help. A partial repair now goes to the audit, and the
    # audit still decides whether it is kept.
    check("continuity repair: most means more than half, not at least one",
          continuity_fixed_most(7, 1) and continuity_fixed_most(3, 1)
          and continuity_fixed_most(2, 0) and not continuity_fixed_most(2, 1)
          and not continuity_fixed_most(7, 4) and not continuity_fixed_most(1, 1),
          "%s %s %s" % (continuity_fixed_most(7, 1), continuity_fixed_most(2, 1),
                        continuity_fixed_most(1, 0)))
    check("continuity repair: the last theft has to be given back, not audited around",
          continuity_fixed_most(1, 0) and not continuity_fixed_most(1, 1))

    _four = {"contradictions": [
        {"quote": "I fired Priya on Monday.", "why": "A says Priya did the firing"},
        {"quote": "I took the van.", "why": "the van was Ethan's"},
        {"quote": "I signed the lease.", "why": "the lease was Ethan's"},
        {"quote": "I sold the boat.", "why": "the boat was Ethan's"}]}
    _fourdraft = ("I fired Priya on Monday. I took the van. I signed the lease. "
                  "I sold the boat.")
    _partial = _rcand + " I sold the boat."
    check("continuity repair: the partial fixture is in band and keeps one theft",
          _lo_v <= len(_partial.split()) <= _hi_v
          and "I sold the boat." in _partial
          and "I fired Priya" not in _partial and "I took the van" not in _partial,
          str(len(_partial.split())))
    _pstay = _ContPassStub([_four, {"contradictions": [
        {"quote": "I sold the boat.", "why": "the boat was Ethan's"}]}], _partial)
    _pstaytexts, _pstayinfo = continuity_pass(_pstay, {"origin": _pcanon,
                                                       "villain_pov": _fourdraft},
                                              verbose=False)
    _pstayrec = _pstayinfo["repaired"]["villain_pov"]
    check("continuity repair: a rewrite that gives back most of the thefts is kept",
          _pstayinfo["applied"] is True and _pstaytexts["villain_pov"] == _partial.strip()
          and _pstayrec["fixed"] == 3 and _pstayrec["kept"] == ["I sold the boat."]
          and _pstayrec["after"] == 1, str(_pstayrec)[:240])
    check("continuity repair: a partial repair is audited, not retried into a corner",
          _pstay.tags == ["villain_pov:continuity", "villain_pov:continuity-repair",
                          "villain_pov:continuity"], str(_pstay.tags))
    check("continuity repair: a partial repair says which sentence it left behind",
          len(_pstayrec["attempts"]) == 0 and _pstayrec["still"] == ["I sold the boat."],
          str(_pstayrec)[:240])

    # The live run of 2026-10-24, the first with partial repairs: the audit sampled ONE
    # theft, the rewrite gave back exactly that sentence - and the confirming audit then
    # sampled three others the first had missed, so the count rose 1 -> 3 and a complete
    # repair was refused for something it had not written. A rewrite is judged on the
    # text now: what it was shown, what is still there, what it invented.
    _onedraft = ("I paid the $420 myself. I fired Priya on Monday. I took the van. "
                 "I signed the lease. I sold the boat.")
    _threelater = {"contradictions": [
        {"quote": "I took the van.", "why": "the van was Ethan's"},
        {"quote": "I signed the lease.", "why": "the lease was Ethan's"},
        {"quote": "I sold the boat.", "why": "the boat was Ethan's"}]}
    # The three sentences the second audit quotes really are in the rewrite, and all
    # three were already in the draft - the rewrite left them alone. 693 + 12 = 705.
    _upcand = _rcand + " I took the van. I signed the lease. I sold the boat."
    check("continuity repair: the rising-count fixture is in band and drops the theft",
          _lo_v <= len(_upcand.split()) <= _hi_v
          and "I fired Priya" not in _upcand, str(len(_upcand.split())))
    _upstub = _ContPassStub([_flag, _threelater], _upcand)
    _uptexts, _upinfo = continuity_pass(_upstub, {"origin": _pcanon,
                                                  "villain_pov": _onedraft},
                                        verbose=False)
    _uprec = _upinfo["repaired"]["villain_pov"]
    check("continuity repair: a rewrite is kept though the next audit counts more",
          _upinfo["applied"] is True and _uptexts["villain_pov"] == _upcand.strip()
          and _uprec["before"] == 1 and _uprec["after"] == 3
          and _uprec["accepted"] is True and _uprec["reason"] == "",
          str(_uprec)[:240])
    check("continuity repair: a higher count of the draft's own sentences is not a move",
          _uprec["moved"] == [] and _uprec["still"] == ["I took the van.",
                                                         "I signed the lease.",
                                                         "I sold the boat."],
          str(_uprec.get("still")))

    # One given back out of two is not most of two, so this is still a refusal: the
    # majority rule has to be a line, not a mood.
    _halfstub = _ContPassStub([_twobefore], _rcand + " I took the van.")
    _hhalf, _halfinfo = continuity_pass(_halfstub, {"origin": _pcanon,
                                                     "villain_pov": _fourdraft},
                                        verbose=False)
    _halfrec = _halfinfo["repaired"]["villain_pov"]
    check("continuity repair: half of the thefts is not most of them",
          _halfinfo["applied"] is False and _hhalf["villain_pov"] == _fourdraft
          and len(_halfrec["attempts"]) == 3
          and _halfrec["reason"] == "the rewrite still keeps 1 of 2 flagged sentence(s)",
          str(_halfrec)[:220])

    # 2026-10-23, the first live repair: the draft was 20% opinion, the rewrite
    # inherited that 20%, and the gate refused it twice for padding the rewrite had
    # not written. A gate stricter than its own brief refuses every rewrite the brief
    # asked for, so the gate moved to the padding the rewrite ADDS.
    _pcanon2 = "I lost the deposit on the flat in March. Priya fired me on Monday."
    _pdraft = ("I thought any man would have. I fired Priya on Monday. "
               * ((_lo_v + 10) // 11))
    _pfix = ("I thought any man would have. I moved the van at 6. "
             * ((_lo_v + 11) // 12))
    check("commentary repair: the draft fixture really is over the ceiling",
          commentary_stats(_pdraft)["commentary_pct"] > COMMENTARY_MAX_PCT,
          str(commentary_stats(_pdraft)["commentary_pct"]))
    check("commentary repair: the fixtures are inside the band",
          _lo_v <= len(_pdraft.split()) <= _hi_v
          and _lo_v <= len(_pfix.split()) <= _hi_v,
          "%d / %d" % (len(_pdraft.split()), len(_pfix.split())))
    _padd = commentary_added(_pdraft, _pfix)
    check("commentary repair: a sentence the draft already had is not new padding",
          _padd["count"] == 0, str(_padd))
    check("commentary repair: a new opinion sentence is counted as new padding",
          commentary_added(_pdraft,
                           _pdraft + " I thought I had done what any man would do.")
          ["count"] == 1)
    check("commentary repair: a new sentence that carries a number is not padding",
          commentary_added(_pdraft, _pdraft + " I signed nothing on the 9th.")
          ["count"] == 0)

    _inherit = _ContPassStub([_flag, _none], _pfix)
    _itexts, _iinfo = continuity_pass(_inherit, {"origin": _pcanon2,
                                                 "villain_pov": _pdraft},
                                      verbose=False)
    check("continuity repair: padding the draft already had does not refuse the fix",
          _iinfo["applied"] is True
          and _itexts["villain_pov"] == _pfix.strip(), str(_iinfo["repaired"]))
    check("continuity repair: the repair says the opinion is still over the ceiling",
          _iinfo["repaired"]["villain_pov"]["still_over_commentary"] is True
          and _iinfo["repaired"]["villain_pov"]["commentary_pct"] > COMMENTARY_MAX_PCT,
          str(_iinfo["repaired"]))

    _pad_add = ("I paid the $420 myself. I thought any man would have. "
                * ((_lo_v + 10) // 11))
    check("commentary repair: the padding fixture is inside the band",
          _lo_v <= len(_pad_add.split()) <= _hi_v, str(len(_pad_add.split())))
    _padstub = _ContPassStub([_flag], _pad_add)
    _padtexts, _padinfo = continuity_pass(_padstub, {"origin": _pcanon,
                                                     "villain_pov": _psib},
                                          verbose=False)
    check("continuity repair: a rewrite that adds an opinion sentence is refused",
          _padinfo["applied"] is False and _padtexts["villain_pov"] == _psib
          and "padding" in _padinfo["repaired"]["villain_pov"]["reason"],
          str(_padinfo["repaired"]))

    # A round is progress, not a verdict. The live repair of 2026-10-23 removed one
    # of four thefts; the old "must be clean" rule refused it, so a family with four
    # could never move. The count may fall over several rounds, and the LAST audit is
    # the one that decides. What a round may NOT do is hand a theft to a sentence the
    # draft never had, so the round-1 rewrite keeps one of the draft's own sentences
    # ("I kept his keys.") and drops the other two.
    # The draft carries a fourth theft the first audit does not sample ("I signed the
    # lease."). It stays in the round-1 rewrite word for word, so the survivor the
    # second audit reports is one the draft already had - progress, not a move.
    _r1 = "I signed the lease. " + "I paid the $420 myself. " * 138
    _r2 = "I signed nothing on the 9th. " + "I paid the $420 myself. " * 138
    check("continuity repair: the round fixtures are inside the band",
          _lo_v <= len(_r1.split()) <= _hi_v and _lo_v <= len(_r2.split()) <= _hi_v,
          "%d / %d" % (len(_r1.split()), len(_r2.split())))
    _three = {"contradictions": [
        {"quote": "I fired Priya on Monday.", "why": "A says Priya did the firing"},
        {"quote": "I took the van.", "why": "the van was Ethan's"},
        {"quote": "I kept his keys.", "why": "the keys were Ethan's"}]}
    _sib3 = ("I fired Priya on Monday. I took the van. I kept his keys. "
             "I signed the lease.")
    _oneA = {"contradictions": [{"quote": "I signed the lease.",
                                 "why": "the lease was Ethan's"}]}

    _onestub = _ContPassStub([_three, _oneA], _r1)
    _otexts, _oinfo = continuity_pass(_onestub, {"origin": _pcanon,
                                                 "villain_pov": _sib3},
                                      verbose=False)
    check("continuity repair: a round that removes some of the thefts is kept",
          _oinfo["applied"] is True and _otexts["villain_pov"] == _r1.strip()
          and _oinfo["after"] == 1 and _oinfo["ok"] is False,
          str(_oinfo["repaired"]))

    _roundstub = _ContPassStub([_three, _oneA, _oneA, _none], [_r1, _r2])
    _rtexts, _rinfo = continuity_repair_rounds(_roundstub,
                                               {"origin": _pcanon,
                                                "villain_pov": _sib3},
                                               verbose=False)
    check("continuity rounds: it repairs, re-audits, then repairs what is left",
          _rinfo["ok"] is True and _rinfo["applied"] is True
          and _rtexts["villain_pov"] == _r2.strip(), str(_rinfo["history"]))
    check("continuity rounds: the verdict is the last audit, not the first",
          [h["after"] for h in _rinfo["history"]] == [1, 0], str(_rinfo["history"]))
    check("continuity rounds: it reports the whole way down",
          _rinfo["before"] == 3 and _rinfo["after"] == 0
          and [h["before"] for h in _rinfo["history"]] == [3, 1],
          str(_rinfo["history"]))
    check("continuity rounds: both rounds pay for their own calls",
          _roundstub.tags == ["villain_pov:continuity", "villain_pov:continuity-repair",
                             "villain_pov:continuity",
                             # the clean verdict is confirmed by a second audit
                             "villain_pov:continuity", "villain_pov:continuity-repair",
                             "villain_pov:continuity", "villain_pov:continuity"],
          str(_roundstub.tags))

    # A round that changes nothing is the end of the line: spending again would buy
    # the same answer.
    _stallstub = _ContPassStub([_three], _sib3 + " I moved the van at 6.")
    _sttexts, _stinfo = continuity_repair_rounds(_stallstub,
                                                 {"origin": _pcanon,
                                                  "villain_pov": _sib3},
                                                 verbose=False)
    check("continuity rounds: a round that changes nothing ends the loop",
          _stinfo["applied"] is False and _stinfo["ok"] is False
          and len(_stinfo["history"]) == 1 and _sttexts["villain_pov"] == _sib3,
          str(_stinfo["history"]))

    _budgetstub = _ContPassStub([_three, _oneA], _r1)
    _btexts, _binfo = continuity_repair_rounds(_budgetstub,
                                               {"origin": _pcanon,
                                                "villain_pov": _sib3},
                                               verbose=False, rounds=1)
    check("continuity rounds: the round budget is a budget, not a suggestion",
          len(_binfo["history"]) == 1 and _binfo["ok"] is False
          and _binfo["applied"] is True, str(_binfo["history"]))

    # A round that gave something back has to earn the next round even when its count
    # came out higher: every round is a fresh sample, so the number is not the progress.
    _uproundstub = _ContPassStub([_flag, _threelater, _none], _upcand)
    _uptexts2, _upinfo2 = continuity_repair_rounds(_uproundstub,
                                                   {"origin": _pcanon,
                                                    "villain_pov": _onedraft},
                                                   verbose=False)
    check("continuity rounds: a round that gave something back goes again",
          len(_upinfo2["history"]) == 2 and _upinfo2["ok"] is True
          and [h["after"] for h in _upinfo2["history"]] == [3, 0]
          and _uptexts2["villain_pov"] == _upcand.strip(),
          str(_upinfo2["history"]))

    _cleanstub = _ContPassStub([_none])
    _ctexts, _cinfo = continuity_pass(_cleanstub, {"origin": _pcanon,
                                                   "villain_pov": _psib}, verbose=False)
    check("continuity repair: a clean family pays for two audits and nothing else",
          _cinfo["applied"] is False and _cinfo["ok"] is True
          and _cinfo["passes"] == 2
          and _cleanstub.tags == ["villain_pov:continuity", "villain_pov:continuity"],
          str(_cleanstub.tags))

    _rsys, _rusr = continuity_repair_prompts(_pcanon, "origin", "villain_pov", _psib,
                                             _flag["contradictions"])
    check("continuity repair: the brief quotes the sentence and the owner's account",
          "I fired Priya on Monday." in _rusr and _pcanon in _rusr
          and "Priya did the firing" in _rusr, _rusr[:200])
    check("continuity repair: the brief carries the length the account can meet, and "
          "forbids invention",
          "between %d and %d words" % tuple(_pown) in _rusr
          and "Do NOT invent a new person" in _rsys, _rusr[-300:])
    # Told only the band, the model compressed 743 words to 558 on 2026-10-24. The
    # draft's own count is now in the brief so the rewrite has a length to hold.
    check("continuity repair: the brief names the draft's own word count",
          "%d words now" % len(_psib.split()) in _rusr, _rusr[-260:])
    # ...and its OWN sentence count, which the live run of 2026-10-25 could not hold:
    # told "keep the same number of sentences" it came back three sentences longer.
    _rsents = len(split_sentences(_psib))
    check("continuity repair: the brief says how many sentences must come back",
          "%d sentences and %d words now" % (_rsents, len(_psib.split())) in _rusr
          and "exactly %d sentences" % _rsents in _rusr
          and "keeps its %d sentences" % _rsents in _rusr, _rusr[:400])
    check("continuity repair: the brief asks for one replacement per flagged sentence",
          "one replacement " in _rusr and "1 flagged sentence(s)" in _rusr,
          _rusr[-300:])

    check("continuity repair: the brief forbids paraphrasing the theft",
          "same theft" in _rsys, _rsys[-300:])

    # ---- the length gate: a draft forged OUTSIDE its band is held to its own length ----
    # The shipped failure of 2026-10-25: `bystander_pov` is 396-489 words in the real
    # families, the repair demanded 690-753, and every rewrite was refused at the length
    # gate before the copy was ever counted - six refusals, two families, 0 of 2 repaired,
    # 18 calls and 86k tokens spent for nothing. A hand-built perfect in-place repair was
    # refused for being the length the draft already was.
    _shortdraft = ("I lost the deposit on the flat in March. "
                   "I kept the mood light at six.")
    while len(_shortdraft.split()) < 396:
        _shortdraft += " I paid the caterer 300 on the day."
    _shortdraft = _shortdraft.strip()
    _shortcand = _shortdraft.replace("I lost the deposit on the flat in March.",
                                     "I paid the $420 myself.")
    _swin = continuity_length_window("bystander_pov", _shortdraft)
    check("continuity length: a draft forged short gets its own window, not the band",
          _swin["in_band"] is False
          and _swin["own"][0] <= len(_shortdraft.split()) <= _swin["own"][1]
          and not (_lo_v <= len(_shortdraft.split()) <= _hi_v), str(_swin))
    check("continuity length: a rewrite level with that draft is inside its window",
          continuity_length_ok(_swin, len(_shortcand.split())), str(_swin))
    check("continuity length: a cut or a blow-up of that draft is still refused",
          not continuity_length_ok(_swin, int(len(_shortdraft.split()) * 0.75))
          and not continuity_length_ok(_swin, 1200), str(_swin))
    _inband = _banded("I lost the deposit on the flat in March. I kept the mood light.")
    check("continuity length: an account that meets its band is still held to it - a "
          "25% cut is refused",
          continuity_length_ok(continuity_length_window("villain_pov", _inband),
                              len(_inband.split()))
          and not continuity_length_ok(continuity_length_window("villain_pov", _inband),
                                       int(len(_inband.split()) * 0.75)),
          str(len(_inband.split())))
    _bsys, _busr = continuity_repair_prompts(_pcanon, "origin", "bystander_pov",
                                             _shortdraft, _flag["contradictions"])
    check("continuity repair: a 396-word account is not briefed with the 690-753 band",
          "between %d and %d words" % (_lo_v, _hi_v) not in _busr
          and "between %d and %d words" % tuple(_swin["own"]) in _busr,
          _busr[-300:])
    _bstub = _ContPassStub([_none, _none], _shortcand)
    _btexts, _binfo = continuity_pass(_bstub, {"origin": _pcanon,
                                               "bystander_pov": _shortdraft},
                                      verbose=False)
    check("continuity repair: the shipped shape - a 396-word account - is repaired "
          "instead of refused for its length",
          _binfo["applied"] is True and _binfo["ownership_before"] == 1
          and _binfo["ownership_after"] == 0
          and _btexts["bystander_pov"] == _shortcand,
          str(_binfo["repaired"])[:300])

    # The model has to fill the gap with something, and it filled it by restating the
    # theft. What is already B's is in A's own text, so it is handed over rather than
    # left to be invented.
    _bid2 = {"narrator": {"name": "Ethan Morales"},
             "villain": {"name": "Marco Alvarez"}}
    _atext = ("Ethan paid the $420 himself. Marco signed the lease in 2019. "
              "The van was Ethan's. Uncle Marco drove it to Dayton.")
    _owns = continuity_owned_facts(_atext, _bid2, "villain_pov")
    check("continuity repair: B is handed the facts A gives him",
          any("Marco signed the lease" in x for x in _owns)
          and any("Uncle Marco drove it" in x for x in _owns), str(_owns))
    check("continuity repair: the narrator's own facts are not handed to B",
          not any("Ethan paid" in x for x in _owns), str(_owns))
    check("continuity repair: a bystander is not handed the offender's facts",
          continuity_owned_facts(_atext, _bid2, "bystander_pov") == [])
    check("continuity repair: no bible, no owned facts",
          continuity_owned_facts(_atext, None, "villain_pov") == [])
    _bsys, _busr = continuity_repair_prompts(_atext, "origin", "villain_pov",
                                             "I signed the lease in 2019.",
                                             _flag["contradictions"], _bid2)
    check("continuity repair: the owned facts reach the brief",
          "WHAT IS ALREADY B's" in _busr
          and "Marco signed the lease in 2019." in _busr, _busr[-400:])

    # ---- publish blockers: everything measured, nothing ignored ----
    check("blockers: a failing title blocks, it does not just get noted",
          publish_blockers({"titles": {"audit": {"ok": False}}}) == ["titles"])
    check("blockers: a clean family has none",
          publish_blockers({"titles": {"audit": {"ok": True}},
                            "length_contract": {"accounts": {"origin": {"ok": True}},
                                                "ok": True}}) == [])
    check("blockers: every failed measure is named, in a fixed order",
          publish_blockers({"family_overlap": {"ok": False},
                            "length_contract": {"accounts": {"x": {}}, "ok": False},
                            "filler": {"accounts": {"x": {}}, "ok": False},
                            "commentary": {"accounts": {"x": {}}, "ok": False},
                            "continuity": {"accounts": {"x": {}}, "ok": False},
                            "titles": {"audit": {"ok": False}}})
          == ["family_overlap", "length_contract", "filler", "commentary",
              "continuity", "titles"])

    # sentence openers must never become "facts a rewrite may not drop"
    _pt = protected_tokens("And it rained all night. But the leak stayed. And nobody "
                           "came. But the seal was gone. When the letter arrived. "
                           "When Maya signed it for $4,200.")
    check("facts: sentence openers are not protected",
          not ({"and", "but", "when"} & _pt), str(sorted(_pt)))
    check("facts: real names and numbers stay protected",
          "maya" in _pt and "$4,200" in _pt, str(sorted(_pt)))
    # Measured on real drafts: the mid-sentence branch protected "you" in twenty of them,
    # and a remorse rewrite was refused for dropping "did".
    _pt2 = protected_tokens('She said, "Did you hear the part about Mia?" Then the '
                            'manager asked again, "Can you sign it?"')
    check("facts: an ordinary word capitalised mid-sentence is not a fact",
          not ({"did", "can", "you", "she", "the", "then"} & _pt2), str(sorted(_pt2)))
    check("facts: a name capitalised mid-sentence is still a fact",
          "mia" in _pt2, str(sorted(_pt2)))

    # the sentence law left the writers and now briefs the repair pass
    _writers = (_origin_sys + villain_pov_prompts(_bible, "draft", None)[0]
                + bystander_pov_prompts(_bible, "draft", None, None)[0])
    check("repair: the sentence law is out of every writer prompt",
          "SENTENCE LENGTH - a hard rule" not in _writers)
    check("repair: the sentence law now briefs the repair pass",
          "SENTENCE LENGTH - a hard rule" in repair_prompts("text", ["fix this"])[0])
    check("repair: the brief names the actual problems",
          any("comparison" in i for i in
              repair_brief(audit_text("He came at me like a freight train."))))
    check("repair: the brief catches a stated lesson",
          any("lesson" in i for i in
              repair_brief(audit_text("It taught me to keep every receipt."))))
    check("repair: a clean draft produces no brief",
          repair_brief(audit_text("The ticket was #8421. Maya signed it on March 3. "
                                  "I kept the receipt. Rafael denied the leak. "
                                  "The seal arrived.")) == [])

    # one onlooker or several: the bible's roster decides, not the writer's mood
    _scene2 = bystander_scene({"side_characters": [
        {"name": "Riley Kim", "role": "Colleague who laughed",
         "what_they_saw": "Evelyn's public admonishment and the parking incident"},
        {"name": "Samuel Ortiz", "role": "Department Chair",
         "what_they_saw": "Witnessed Evelyn's admonishment in the department office"}]})
    check("onlookers: the witness speaks, not the passer-by",
          _scene2["lead"] == "Samuel Ortiz", str(_scene2))
    check("onlookers: the others are named for the group voice",
          _scene2["others"] == ["Riley Kim"], str(_scene2))
    check("onlookers: two names mean group mode", _scene2["onlookers"] == 2)
    check("onlookers: one name means solo mode",
          bystander_scene({"side_characters": [{"name": "Mo", "role": "watcher"}]})
          ["onlookers"] == 1)
    check("onlookers: no roster enforces nothing",
          bystander_scene({})["onlookers"] == 0 and bystander_scene({})["lead"] is None)
    check("onlookers: a tie keeps the bible's order",
          bystander_scene({"side_characters": [
              {"name": "A", "what_they_saw": "Saw it happen"},
              {"name": "B", "what_they_saw": "Saw it happen"}]})["lead"] == "A")
    check("onlookers: heard-it-later loses to being there",
          bystander_scene({"side_characters": [
              {"name": "A", "what_they_saw": "Heard rumours of a supervisor and "
                                             "later saw the evidence"},
              {"name": "B", "what_they_saw": "Noticed the log was edited"}]})["lead"] == "B")

    _grp = bystander_pov_prompts({"side_characters": [
        {"name": "Elena", "role": "Senior nurse", "what_they_saw": "Witnessed it"},
        {"name": "Samir", "role": "Junior nurse", "what_they_saw": "Saw it"}]},
        "draft", None, None)[0]
    # Whole banners, because "ONE ONLOOKER" is a substring of "MORE THAN ONE
    # ONLOOKER" and "the rest of us" wraps across a line in the rendered prompt.
    _grp_banner = "WHO IS SPEAKING - MORE THAN ONE ONLOOKER:"
    _solo_banner = "WHO IS SPEAKING - ONE ONLOOKER:"
    check("onlookers: the group prompt asks for the group voice",
          _grp_banner in _grp and "me and the others" in _grp)
    check("onlookers: the group prompt names the others", "Samir" in _grp)
    check("onlookers: the group prompt forbids a chorus",
          "chorus" in _grp and _solo_banner not in _grp)
    _solo = bystander_pov_prompts({"side_characters": [
        {"name": "Mo", "role": "watcher", "what_they_saw": "Saw it"}]},
        "draft", None, None)[0]
    check("onlookers: the solo prompt forbids speaking for others",
          _solo_banner in _solo and "none of us said" in _solo)
    check("onlookers: the two banners never both appear",
          _solo_banner not in _grp and _grp_banner not in _solo)

    _two = {"onlookers": 2, "lead": "Elena"}
    _one = {"onlookers": 1, "lead": "Mo"}
    _alone = "I watched him walk her out. I said nothing."
    _group = ("I was on the late shift with the others. We watched him walk her out. "
              "None of us said anything.")
    check("onlookers: a group account with no group voice is caught",
          onlooker_shape_penalty(onlooker_shape_stats(_alone, _two)) == 1)
    check("onlookers: the group cue is quoted back",
          "none of us" in (onlooker_shape_stats(_group, _two)
                           ["onlooker_group_examples"] or []),
          str(onlooker_shape_stats(_group, _two)["onlooker_group_examples"]))
    check("onlookers: a group account that speaks for the group passes",
          onlooker_shape_penalty(onlooker_shape_stats(_group, _two)) == 0)
    check("onlookers: a solo account that speaks for a group is caught",
          onlooker_shape_penalty(onlooker_shape_stats(_group, _one)) == 1)
    check("onlookers: a solo account that stays singular passes",
          onlooker_shape_penalty(onlooker_shape_stats(_alone, _one)) == 0)
    check("onlookers: no roster, no rule",
          onlooker_shape_penalty(onlooker_shape_stats(_group, {})) == 0
          and onlooker_shape_penalty(onlooker_shape_stats(_group, None)) == 0)
    check("onlookers: the casting failure reaches the bystander brief",
          any("group" in i for i in
              repair_brief(audit_text(_alone, _two), "bystander_pov")))
    check("onlookers: the same draft is not briefed for the origin",
          not any("the rest of us" in i for i in
                  repair_brief(audit_text(_alone, _two), "origin")))
    check("onlookers: the audit carries the mode it was given",
          audit_text(_alone, _two)["onlooker_mode"] == "group"
          and audit_text(_alone, _one)["onlooker_mode"] == "solo"
          and audit_text(_alone)["onlooker_mode"] == "")
    _one_cue = "I was on the late shift with the others. We watched him walk her out."
    check("onlookers: one cue is not enough for a group account",
          onlooker_shape_stats(_one_cue, _two)["onlooker_group_cues"] == 1
          and onlooker_shape_penalty(onlooker_shape_stats(_one_cue, _two)) == 1)
    _quoted = ('He said, "We\u2019re moving forward," and I said nothing. I watched '
               "him walk her out.")
    check("onlookers: somebody else saying \"we\" is not the group voice",
          onlooker_shape_stats(_quoted, _two)["onlooker_group_cues"] == 0
          and onlooker_shape_penalty(onlooker_shape_stats(_quoted, _two)) == 1)
    check("onlookers: the group prompt asks for two cues and rules out quoting",
          "at least two" in _grp and "Quoting somebody else" in _grp)
    _pov_card = {"pov": "First-person singular."}
    check("onlookers: the card's singular POV is overridden for a group account",
          "not one person alone" in style_block(_pov_card, group_onlooker=True))
    check("onlookers: that same card is left alone for every other account",
          "not one person alone" not in style_block(_pov_card)
          and "Point of view" in style_block(_pov_card))
    # The option only matters if the account asks for it.
    _grp_card = bystander_pov_prompts({"side_characters": [
        {"name": "Elena", "role": "Senior nurse", "what_they_saw": "Witnessed it"},
        {"name": "Samir", "role": "Junior nurse", "what_they_saw": "Saw it"}]},
        "draft", None, _pov_card)[0]
    check("onlookers: the group prompt overrides the card's singular POV",
          "not one person alone" in _grp_card)
    _solo_card = bystander_pov_prompts({"side_characters": [
        {"name": "Mo", "role": "watcher", "what_they_saw": "Saw it"}]},
        "draft", None, _pov_card)[0]
    check("onlookers: the solo prompt does not carry that override",
          "not one person alone" not in _solo_card
          and "Point of view" in _solo_card)
    check("onlookers: neither roster sentence dangles a verb",
          "were there for it" not in _grp and "_{" not in _grp)

    # --- backstory: the grounding the narrator's account opens on -----------------
    _grounded = ("I had worked the front desk at my father's yard for eleven years, "
                 "and my brother ran the books. Then the letter arrived.")
    _bare = "The letter arrived on a Tuesday and I read it twice."
    check("backstory: an account that grounds the listener passes",
          backstory_penalty(backstory_stats(_grounded)) == 0,
          str(backstory_stats(_grounded)))
    check("backstory: an account with no grounding at all is caught",
          backstory_penalty(backstory_stats(_bare)) == 1)
    check("backstory: naming the person without the years is caught",
          backstory_penalty(backstory_stats(
              "My brother took the money. The letter arrived.")) == 1)
    check("backstory: the years without naming anyone is caught",
          backstory_penalty(backstory_stats(
              "I had worked there for eleven years when the letter arrived.")) == 1)
    _long = " ".join(["I had worked at my brother's yard for eleven years and we "
                      "kept every receipt."] * 10)
    _ls = backstory_stats(_long)
    check("backstory: grounding that runs long is caught",
          _ls["backstory_words"] > BACKSTORY_MAX_WORDS
          and backstory_penalty(_ls) == 1, str(_ls))
    _late = backstory_stats(("The letter arrived. " * 80)
                            + "I had worked there for eleven years with my brother.")
    check("backstory: grounding placed after the opening window does not count",
          not _late["backstory_tenure"] and _late["backstory_sentences"] == 0
          and backstory_penalty(_late) == 1, str(_late))
    check("backstory: the failure reaches the origin's brief",
          any("back story" in i for i in
              repair_brief(audit_text(_bare), "origin")))
    check("backstory: no other account is briefed for it",
          not any("back story" in i
                  for i in repair_brief(audit_text(_bare), "villain")
                  + repair_brief(audit_text(_bare), "bystander")))
    check("backstory: the origin tag counts it and the others do not",
          violation_count(audit_text(_bare), "origin")
          == violation_count(audit_text(_bare), "") + 2)
    _akey = next(iter(ARCHETYPES))
    _prem = {"archetype": _akey, "narrator_role": "a clerk", "world": "a depot",
             "villain": "a foreman", "injustice": "a false claim",
             "stakes": "a house", "vindication": "a letter"}
    check("backstory: the bible is asked to carry it",
          "backstory" in BIBLE_FIELDS and "backstory" in REQUIRED_BIBLE_KEYS
          and "back story" in bible_prompts(
              ARCHETYPES[_akey], _prem, None, None, [])[0].lower())
    check("backstory: the household words this shape actually uses are recognised",
          all(_BACKSTORY_RELATION.search("my %s moved in" % w) for w in
              ("housemate", "flatmate", "roommate", "landlord", "tenant",
               "girlfriend", "stepbrother"))
          and not _BACKSTORY_RELATION.search("the invoice arrived on Tuesday"))
    check("backstory: an opening that names the housemate and the years scores clean",
          backstory_penalty(backstory_stats(
              "Ethan has been my housemate since June twelfth, 2022. We share the "
              "kitchen and the bathroom.")) == 0)
    check("backstory: and the audit exposes it, not just the regex",
          audit_text("Ethan has been my housemate since June twelfth, 2022. We "
                     "share the kitchen and the bathroom.")["backstory_relationship"])
    _origin_prompt = origin_prompts({}, {"narrator": "x"}, None)[0]
    check("backstory: the origin prompt opens on it, in order",
          "1. BACKSTORY" in _origin_prompt and "2. HOOK" in _origin_prompt
          and "3. ESCALATION" in _origin_prompt and "4. CLIMAX" in _origin_prompt
          and "5. LANDING" in _origin_prompt)
    check("backstory: the card's mid-action rule is reconciled for the origin",
          "inside that motion" in style_block(
              {"opening_pattern": "starts mid-action in first person"},
              backstory_opening=True))
    check("backstory: every other account keeps the card line verbatim",
          "starts mid-action" in style_block(
              {"opening_pattern": "starts mid-action in first person"}))

    # the splitter's subject test: the joint it used to throw away
    check("rhythm: a capital I counts as a subject after the conjunction",
          bool(SUBJECT_START_RE.match("I wrote the number in a notebook.")))
    check("rhythm: and a bare participle still does not",
          not SUBJECT_START_RE.match("telling me to stop.")
          and not SUBJECT_START_RE.match("said nothing."))
    _ci = ("I tallied every receipt in the drawer, and I filed them by colour every "
           "single week without ever failing to reconcile the running total. " * 6).strip()
    _ci_out, _ci_n = split_long_sentences(_ci)
    check("rhythm: the pass now ACTS on an and-I joint instead of ignoring it",
          _ci_n > 0 and rhythm_stats(_ci_out)["median"] < rhythm_stats(_ci)["median"],
          "%d splits, median %s -> %s" % (_ci_n, rhythm_stats(_ci)["median"],
                                          rhythm_stats(_ci_out)["median"]))

    # the median walk: the two failures the critic named, pinned as numbers
    _walk_src = ("I counted every carton in the fridge, and I wrote the number in a "
                 "notebook. " * 10).strip()
    check("rhythm: a flat 16-word draft sits over the median ceiling",
          rhythm_stats(_walk_src)["median"] > RHYTHM_MEDIAN_CEILING,
          str(rhythm_stats(_walk_src)))
    check("rhythm: the run-on pass alone cannot move that median",
          split_long_sentences(_walk_src)[0] == _walk_src)
    _walk_out, _walk_n = split_to_median(_walk_src)
    check("rhythm: the median walk brings it to the ceiling or under",
          rhythm_stats(_walk_out)["median"] <= RHYTHM_MEDIAN_CEILING
          and rhythm_stats(_walk_out)["median"] >= RHYTHM_SOFT_MIN,
          str(rhythm_stats(_walk_out)))
    check("rhythm: the walk loses no word and reorders none",
          [w.strip(".,;:").lower() for w in _walk_out.split()]
          == [w.strip(".,;:").lower() for w in _walk_src.split()])
    _tiny_out, _ = split_to_median(("I lock the front door every night, and I check "
                                    "it twice. " * 12).strip())
    check("rhythm: the walk refuses a threshold that reads staccato",
          rhythm_stats(_tiny_out)["median"] >= RHYTHM_SOFT_MIN,
          str(rhythm_stats(_tiny_out)))
    _calm = ("One. " + "I went home and slept. " * 12).strip()
    check("rhythm: a draft already inside the ceiling is returned untouched",
          split_to_median(_calm)[0] == _calm and split_to_median(_calm)[1] == 0)

    # the opening footprint
    _op = origin_prompts({}, {"narrator": "x"}, None)[0]
    check("backstory: the opening footprint is the first sentence or two",
          "the FIRST sentence, at most the first two" in _op
          and "first 2-4 sentences" not in _op)
    check("backstory: the brief forbids stacking scene-setting before the action",
          "ALREADY AN EVENT" in _op and "stalls the hook" in _op)
    check("backstory: the grounding is still demanded, so the audit stays satisfiable",
          "who the other person is to the narrator" in _op
          and "how long that" in _op)
    _gov = style_block({"opening_pattern": "starts mid-action in first person"},
                       backstory_opening=True)
    check("opening: the card line no longer grants a 2-4 sentence preamble",
          "first 2-4 sentences" not in _gov and "inside that motion" in _gov)
    check("opening: and it names the deduction the critic would make",
          "hook stalling" in _gov)

    class _RepairStub:
        def __init__(self, reply):
            self.reply, self.n = reply, 0

        def chat(self, system, user, **kw):
            self.n += 1
            return self.reply

    _flagged = ("He came at me like a freight train. The ticket was #8421. "
                "Maya signed it on March 3. I kept the receipt. Rafael denied the leak. "
                "The compressor seal arrived on the 28th.")
    _fixed = ("He came at me and said my name. The ticket was #8421. "
              "Maya signed it on March 3. I kept the receipt. Rafael denied the leak. "
              "The compressor seal arrived on the 28th.")
    _g_clean = _RepairStub("(must never be asked for)")
    _o, _i = repair_pass(_g_clean, "The ticket was #8421. Maya signed it on March 3. "
                                   "I kept the receipt. Rafael denied the leak. "
                                   "The seal arrived.", "t", verbose=False)
    check("repair: no call when the audit is clean", _g_clean.n == 0, str(_i))
    _g_ok = _RepairStub(_fixed)
    _o, _i = repair_pass(_g_ok, _flagged, "t", verbose=False)
    check("repair: an improvement is accepted",
          _i["applied"] and _o == _fixed and _i["violations_after"] < _i["violations_before"],
          str(_i))
    _g_same = _RepairStub(_flagged)
    _o, _i = repair_pass(_g_same, _flagged, "t", verbose=False)
    check("repair: an unchanged rewrite is rejected",
          not _i["applied"] and _o == _flagged and "did not reduce" in _i["reason"], str(_i))
    _g_lossy = _RepairStub(_fixed.replace("#8421", "the ticket"))
    _o, _i = repair_pass(_g_lossy, _flagged, "t", verbose=False)
    check("repair: a rewrite that drops a fact is rejected",
          not _i["applied"] and "dropped" in _i["reason"], str(_i))

    # The landing cannot be collateral damage of a body rejection. Measured on a 120b
    # family: the repair fixed 3 violations including the landing, was vetoed for one
    # lost price, and the origin shipped with closing_questions.origin empty.
    _body = ("He came at me like a freight train. The ticket was #8421. "
             "Maya signed it on March 3. I kept the receipt. "
             "Rafael denied the leak. The seal arrived on the 28th.")
    _landing = "Would you have stayed quiet?"
    _g_rescue = _RepairStub((_fixed + " " + _landing).replace("#8421", "the ticket"))
    _ro, _ri = repair_pass(_g_rescue, _body, "origin", verbose=False)
    check("landing: a rejected repair still gives up its closing question",
          not _ri["applied"] and _ri["landing"]["salvaged"]
          and closing_question_stats(_ro)["has_question"], str(_ri))
    check("landing: the salvaged page keeps the draft's body byte-identical",
          _ro.startswith(_body.rstrip())
          and protected_tokens(_body) <= protected_tokens(_ro), _ro[-80:])
    check("landing: the villain is exempt, so nothing is salvaged for it",
          not salvage_landing(_body, _fixed + " " + _landing, "villain_pov",
                              verbose=False)[1]["salvaged"])
    check("landing: a draft that already lands is left alone",
          not salvage_landing(_body + " " + _landing, _fixed + " " + _landing,
                              "origin", verbose=False)[1]["salvaged"])
    check("landing: a rejected rewrite with no question of its own salvages nothing",
          not salvage_landing(_body, _fixed, "origin", verbose=False)[1]["salvaged"])

    # A prompt that argues with itself makes behaviour a coin flip. The repair brief
    # demands a closing question and the system prompt used to forbid questions
    # outright; found by making a live call, where the model wrote the question
    # anyway and the contradiction went unnoticed.
    _landing_issues = repair_brief(
        audit_text("He spoke to me. The room went quiet. I said nothing. "
                   "The door shut behind him."), "origin")
    _sys_repair, _ = repair_prompts("x", _landing_issues)
    check("prompts: the brief asks for a landing and the system prompt allows it",
          any("question" in i for i in _landing_issues)
          and "closing question" in _sys_repair, _sys_repair[-200:])
    _sys_rhythm, _ = rhythm_prompts("x")
    check("prompts: the rhythm editor is told not to delete the closing question",
          "closing question" in _sys_rhythm, _sys_rhythm[-200:])
    check("prompts: the prompts no longer ban questions outright",
          "comparisons or questions" not in _sys_repair
          and "comparisons or questions" not in _sys_rhythm)

    # The mirror case: a rewrite that is ACCEPTED on the body while dropping a landing
    # the draft already had. Nothing else on those paths looks at the last line.
    _landed_body = _body + " Did you ever stay quiet?"
    _lost_landing = _fixed
    _ro2, _ri2 = restore_landing(_landed_body, _lost_landing, "origin", verbose=False)
    check("landing: an accepted rewrite that drops the question gets it back",
          _ri2["restored"] and closing_question_stats(_ro2)["has_question"], str(_ri2))
    check("landing: the restored line is the draft's own question",
          closing_question_stats(_ro2)["question"] == "Did you ever stay quiet?",
          _ro2[-60:])
    check("landing: the restore leaves the rewrite's body byte-identical",
          _ro2.startswith(_lost_landing.rstrip()), _ro2[:60])
    check("landing: a rewrite that kept its landing is left alone",
          not restore_landing(_landed_body, _landed_body, "origin",
                              verbose=False)[1]["restored"])
    check("landing: the villain is exempt from the restore too",
          not restore_landing(_landed_body, _lost_landing, "villain_pov",
                              verbose=False)[1]["restored"])
    check("landing: nothing is restored when the draft had no landing",
          not restore_landing(_body, _lost_landing, "origin",
                              verbose=False)[1]["restored"])

    # the arc is measured from the quotes, not taken from the critic's word
    _sents = ["one two three four five", "six seven eight nine ten",
              "eleven twelve thirteen fourteen fifteen", "sixteen seventeen eighteen",
              "nineteen twenty twentyone", "twentytwo twentythree twentyfour",
              "twentyfive twentysix twentyseven twentyeight twentynine",
              "thirty thirtyone thirtytwo", "thirtythree thirtyfour",
              "thirtyfive thirtysix thirtyseven"]
    _draft = ". ".join(_sents) + "."
    _rep_ok = arc_report(_draft, {"hook_end_quote": _sents[0], "climax_quote": _sents[6],
                                  "landing_quote": _sents[9]})
    check("arc: a quoted climax is located in the draft", _rep_ok["verified"], str(_rep_ok))
    check("arc: the climax position is measured, not taken on trust",
          _rep_ok["climax_in_band"] is True, str(_rep_ok["positions"]))
    check("arc: the landing is confirmed after the climax",
          _rep_ok["landing_after_climax"] is True, str(_rep_ok))
    _rep_early = arc_report(_draft, {"hook_end_quote": _sents[0], "climax_quote": _sents[1]})
    check("arc: a climax in the first fifth is flagged out of band",
          _rep_early["climax_in_band"] is False, str(_rep_early["positions"]))
    _rep_ghost = arc_report(_draft, {"climax_quote": "this sentence is not in the draft at all"})
    check("arc: a quote too short to be a landmark is refused, not substring-matched",
          _locate_quote("y", ["You should have seen it."], [4], 4)[0] is None)
    check("arc: an unlocatable claim is unverified, not passed",
          _rep_ghost["verified"] is False and _rep_ghost["climax_in_band"] is None,
          str(_rep_ghost))
    check("arc: a missing landing quote makes no claim about the landing",
          _rep_ghost["landing_after_climax"] is None
          and not any("landing" in n for n in _rep_ghost["notes"]), str(_rep_ghost))


    # output guards
    try:
        assert_safe_out_dir(STORY_DIR / "ProRevenge")
        check("guard: refuses reddit_stories/", False, "no exception")
    except SystemExit:
        check("guard: refuses reddit_stories/", True)
    try:
        assert_safe_out_dir(HERE)
        check("guard: refuses repo root", False, "no exception")
    except SystemExit:
        check("guard: refuses repo root", True)
    check("guard: allows a subfolder",
          assert_safe_out_dir(HERE / "forge_samples").name == "forge_samples")

    # archetypes + premise factory
    check("archetypes: at least 6", len(ARCHETYPES) >= 6, str(len(ARCHETYPES)))
    check("archetypes: all have evidence", all(a.get("evidence") for a in ARCHETYPES.values()))
    check("archetypes: every shape carries an aftermath contract",
          all(str(a.get("origin_note") or "").strip()
              and str(a.get("bible_note") or "").strip()
              and str(a.get("critic_stakes") or "").strip()
              for a in ARCHETYPES.values()))
    total = total_premises()
    check("premises: >100k combinations", total > 100_000, f"{total}")
    rng = random.Random(7)
    ledger = {"used_premises": [], "used_names": [], "archetype_counts": {}}
    first = build_premise("corporate_injustice", ledger, rng)
    check("premise: has every wheel", all(k in first for k in
          ("archetype", "world", "narrator_role", "villain", "injustice", "stakes", "vindication")))
    check("premise: summary is readable", "at stake" in summary_line(first))
    check("premise: a recorded summary wins over reconstructed wheels",
          summary_line(dict(first, summary="My own sentence.")) == "My own sentence.")
    check("premise: and an empty summary falls back to the wheels",
          "at stake" in summary_line(dict(first, summary="   ")))
    # ledger actually prevents repeats
    blocked = {"used_premises": [premise_key(first)], "used_names": [], "archetype_counts": {}}
    second = build_premise("corporate_injustice", blocked, random.Random(7))
    check("ledger: never repeats a used premise", premise_key(second) != premise_key(first))
    plan = plan_premises(25, {"used_premises": [], "used_names": [], "archetype_counts": {}}, None, 3)
    keys = [premise_key(p) for p in plan]
    check("plan: 25 premises are all distinct", len(set(keys)) == 25, f"{len(set(keys))}")
    check("plan: spreads across shapes", len({p['archetype'] for p in plan}) >= 5,
          str(sorted({p['archetype'] for p in plan})))
    check("plan: does not mutate the ledger",
          plan_premises(3, {"used_premises": [], "used_names": [], "archetype_counts": {}}, None, 1)
          and True)

    # style card
    card = {"tone": "dry, furious", "opening_pattern": "in medias res",
            "avoid": ["exposition"], "example_openers": ["They took my badge at 9am."]}
    block = style_block(card)
    check("style card: renders tone", "dry, furious" in block)
    check("style card: renders avoid list", "exposition" in block)
    check("style card: block is empty when absent", style_block(None) == "")
    check("style card: block reaches the prompt",
          "dry, furious" in bible_prompts(ARCHETYPES["boss_humiliation"], first, None, card, [])[0])
    b_sys, b_usr = bible_prompts(ARCHETYPES["boss_humiliation"], first, None, None, ["Zebedee"])
    check("avoid-names reaches the prompt", "Zebedee" in b_usr)
    check("seed text reaches the prompt",
          "a faulty lift" in bible_prompts(ARCHETYPES["boss_humiliation"], first,
                                           "a faulty lift", None, [])[1])

    # wheel balancing: a value already spent is deprioritised
    hot = {"wheel_counts": {"world": {WORLD[0]: 40}}}
    draws = {_pick("world", WORLD, hot, random.Random(i)) for i in range(120)}
    check("wheel balancing: a spent value stops dominating", WORLD[0] not in draws,
          f"{WORLD[0]} still drawn")
    check("wheel balancing: still explores the rest", len(draws) >= 3, str(len(draws)))
    check("wheel balancing: untouched ledger uses every value",
          len({_pick("world", WORLD, {}, random.Random(i)) for i in range(400)}) == len(WORLD))
    st_rec = {"used_premises": [], "used_names": [], "archetype_counts": {}, "wheel_counts": {}}
    record_run(st_rec, first, {}, {"created_at": "now", "out_dir": "x"})
    check("wheel usage is recorded",
          st_rec["wheel_counts"]["world"][first["world"]] == 1)

    # state round-trip
    with tempfile.TemporaryDirectory() as tmp:
        sp = Path(tmp) / "FORGE_STATE.json"
        st = load_state(sp)
        check("state: starts empty", st["used_premises"] == [])
        record_run(st, first, {"narrator": {"name": "Ada"}, "villain": {"name": "Rex"},
                               "side_characters": [{"name": "Mo"}]},
                   {"created_at": "now", "overall": 8.5, "publishable": True,
                    "origin_audit": {"stock_phrase_total": 0}, "out_dir": str(tmp)})
        save_state(sp, st)
        st2 = load_state(sp)
        check("state: survives a round trip", st2["used_premises"] == [premise_key(first)])
        check("state: records the names", set(st2["used_names"]) == {"Ada", "Rex", "Mo"})
        check("state: counts the archetype", st2["archetype_counts"][first["archetype"]] == 1)
        check("state: keeps run history", len(st2["runs"]) == 1 and st2["runs"][0]["overall"] == 8.5)

    # ---- arc pass -------------------------------------------------------------
    # The peak has to land inside ARC_CLIMAX_MIN_PCT..ARC_CLIMAX_MAX_PCT, and the model's
    # word for it is not evidence: the locator's quotes are searched for in the draft and
    # the position is computed from its own words. The family that exposed this measured
    # a peak at 45.9% with a setup running to 33.5%, and nothing acted on it.
    def _arc_draft(peak_pct: float, setup_pct: float, money: str = "$45,000"):
        """30 sentences of 20 words, so sentence i ends at (i+1)/30 of the story."""
        # Word-only filler: the fact guard protects EVERY number in a draft, so a
        # fixture that numbered its own sentences would look like a rewrite that dropped
        # the facts "2" and "20". The single number is the anchor the drop test targets.
        # Punctuated, or split_sentences() merges the whole run into one sentence and
        # the closing question stops being sentence-initial (making "Would" a protected
        # name, which is how this fixture first failed for the wrong reason).
        # Each filler sentence is UNIQUE - a distinct marker word, then the same body -
        # because a cut names one sentence and the matcher has to be able to tell which.
        # Thirty byte-identical fillers made "delete this one" mean "delete all thirty",
        # which gutted the draft and was refused for its length: a fixture fault that is
        # the very hazard the ambiguity guard now reports.
        tags = ("harbour lantern ledger gravel shutter copper tundra marble cistern pigeon "
                "kettle broadsheet turnstile fathom thistle bracken wharf anchor alleyway "
                "burrow cavern dune ember fern bramble jetty cobble pewter ironwood "
                "saltmarsh").split()
        filler = "filler " * 19
        sents = [("%s %s." % (tags[i], filler.strip())) for i in range(30)]

        def at(pct: float) -> int:
            return max(0, min(29, int(round(pct / 100.0 * 30)) - 1))

        sents[at(setup_pct)] = "That Thursday was the last ordinary day of it."
        sents[at(peak_pct)] = "The room fell silent when my name was gone."
        sents[at(peak_pct) + 1] = "The lawyer filed a contest that same week."
        sents[at(90.0)] = "I walked out with the paperwork in a folder."
        sents[3] = "I had %s promised to me." % money
        sents[-1] = "Would you have signed it?"
        quotes = {"setup_end": sents[at(setup_pct)],
                  "public_beat": sents[at(peak_pct)],
                  "turn": sents[at(peak_pct) + 1],
                  "landing": sents[at(90.0)]}
        idx = {"setup": at(setup_pct), "peak": at(peak_pct),
               "turn": at(peak_pct) + 1, "landing": at(90.0), "money": 3,
               "question": len(sents) - 1}
        return " ".join(sents), quotes, idx

    class _ArcStub:
        model = "arc-stub"

        def __init__(self, replies):
            self.replies = list(replies)
            self.calls = 0

        def _next(self):
            self.calls += 1
            r = self.replies.pop(0) if self.replies else ""
            if r == "boom":
                raise ValueError("that reply was not JSON")
            return r

        def chat_json(self, system, user, *, max_tokens=2200, tag="", **kw):
            return self._next()

        def chat(self, system, user, *, max_tokens=1500, temperature=0.9, tag=""):
            # The rewrite comes back as prose now, so it arrives here, not on chat_json.
            return self._next()

    def _repair_reply(story: str, quotes: dict) -> str:
        """A rewrite reply in the contract the prompt asks for: prose, then the marker."""
        return "%s\n\n%s\n%s" % (story, ARC_REPLY_MARKER,
                                   json.dumps(quotes, ensure_ascii=False))

    def _cut_reply(*sentences: str) -> dict:
        """A cut reply: the sentences to delete, exactly as they appear."""
        return {"delete": list(sentences), "why": "fixture"}

    in_band, in_quotes, _ib_idx = _arc_draft(70.0, 10.0)
    early, early_quotes, _e_idx = _arc_draft(46.0, 33.0)
    _early_measured = arc_report(early, _arc_map(early_quotes))
    _sents = split_sentences(early)
    # The fillers between the peak and the landing: deleting them raises the peak's share,
    # because the share is words-before-the-peak over the whole story.
    _after_peak = [_sents[i] for i in range(_e_idx["peak"] + 1, _e_idx["landing"])
                   if i != _e_idx["turn"]]

    g = _ArcStub([dict(in_quotes)])
    kept, ainfo = arc_pass(g, in_band, verbose=False)
    check("arc: an in-band draft is kept and buys no repair call at all",
          kept == in_band and ainfo["applied"] is False and g.calls == 1,
          "%s calls=%d" % (ainfo.get("reason"), g.calls))
    check("arc: an in-band draft reports its measured shape",
          "peak in band" in (ainfo.get("reason") or ""), str(ainfo.get("reason")))
    _replay = arc_report(early, _arc_map(early_quotes))
    check("arc: the measurement records the quotes it measured, so it can be replayed",
          _replay.get("quotes", {}).get("climax_quote") == early_quotes["turn"]
          and arc_report(early, _replay["quotes"])["positions"] == _replay["positions"],
          str(_replay.get("quotes"))[:200])

    check("arc: the fixture really does start out of band",
          _early_measured["positions"]["climax"] < ARC_CLIMAX_MIN_PCT
          and _early_measured["hook_early"] is False
          and arc_shape_ok(_early_measured) is False,
          str(_early_measured["positions"]))

    # A cut list that works, found rather than assumed.
    _working_cut = None
    for _k in range(1, len(_after_peak) + 1):
        _cand, _rem, _mis, _amb = arc_cut_apply(early, _after_peak[:_k])
        _m = arc_report(_cand, _arc_map(early_quotes))
        if _m["verified"] and _m["climax_in_band"] and _m["landing_after_climax"]:
            _working_cut = _after_peak[:_k]
            break
    check("arc: cutting the aftermath CAN move the peak into its band",
          _working_cut is not None, str(_early_measured["positions"]))

    g = _ArcStub([dict(early_quotes), _cut_reply(*_working_cut)])
    fixed, ainfo = arc_pass(g, early, verbose=False)
    _expected = arc_cut_apply(early, _working_cut)[0]
    check("arc: the sentences to delete are applied and the draft is adopted",
          ainfo["applied"] is True and fixed.strip() == _expected.strip(),
          str(ainfo.get("reason")))
    check("arc: the adopted cut is measured from the draft's own words",
          (ainfo.get("after") or {}).get("arc", {}).get("climax_in_band") is True
          and (ainfo.get("after") or {}).get("arc", {}).get("verified") is True,
          str(ainfo.get("after")))
    check("arc: the cut path costs exactly one locate and one cut call",
          g.calls == 2 and ainfo["locate_calls"] == 1 and ainfo["repair_calls"] == 1,
          "calls=%d" % g.calls)

    # One deletion in front of the peak makes the peak's share WORSE, so it is refused,
    # and attempt 2 - the rewrite - is then tried and refused on its own merits.
    g = _ArcStub([dict(early_quotes), _cut_reply(_sents[0]),
                  _repair_reply(early, early_quotes)])
    kept, ainfo = arc_pass(g, early, verbose=False)
    check("arc: a cut that does not move the peak is refused, then the rewrite is tried",
          kept == early and ainfo["applied"] is False and g.calls == 3
          and ainfo["repair_calls"] == 2
          and (ainfo.get("rejected") or {}).get("strategy") == "rewrite",
          str(ainfo.get("rejected")))
    check("arc: a refusal names the attempt that failed and keeps the draft",
          "still wrong" in (ainfo.get("reason") or "")
          and "refused twice" in (ainfo.get("reason") or ""),
          str(ainfo.get("reason")))

    g = _ArcStub([dict(early_quotes), _cut_reply(_sents[_e_idx["money"]])])
    kept, ainfo = arc_pass(g, early, verbose=False)
    check("arc: a cut that deletes an anchored price is refused",
          kept == early and "dropped" in (ainfo.get("reason") or ""),
          str(ainfo.get("reason")))

    g = _ArcStub([dict(early_quotes), _cut_reply(_sents[_e_idx["question"]])])
    kept, ainfo = arc_pass(g, early, verbose=False)
    check("arc: a cut that deletes the closing question is refused",
          kept == early and "closing question" in (ainfo.get("reason") or ""),
          str(ainfo.get("reason")))

    # The peak is the TURN, so this is the sentence whose deletion must break the
    # measurement. Deleting the humiliation beat is allowed - it is not the peak.
    g = _ArcStub([dict(early_quotes), _cut_reply(_sents[_e_idx["turn"]])])
    kept, ainfo = arc_pass(g, early, verbose=False)
    check("arc: a cut that deletes the peak leaves it unlocatable, so it is refused",
          kept == early and "could not be located" in (ainfo.get("reason") or ""),
          str(ainfo.get("reason")))

    g = _ArcStub([dict(early_quotes),
                  _cut_reply("a sentence that is in no version of this draft")])
    kept, ainfo = arc_pass(g, early, verbose=False)
    check("arc: a cut that names a sentence not in the draft is refused as not found",
          kept == early and "not in the draft" in (ainfo.get("reason") or ""),
          str(ainfo.get("reason")))

    g = _ArcStub([dict(early_quotes), _cut_reply(*_sents[:-1])])
    kept, ainfo = arc_pass(g, early, verbose=False)
    check("arc: a cut that guts the story is refused for its length",
          kept == early and "changed length" in (ainfo.get("reason") or ""),
          str(ainfo.get("reason")))

    g = _ArcStub([dict(early_quotes), {"delete": [], "why": "nothing"}])
    kept, ainfo = arc_pass(g, early, verbose=False)
    check("arc: an empty cut list is refused rather than treated as a success",
          kept == early and "named no sentences" in (ainfo.get("reason") or ""),
          str(ainfo.get("reason")))

    # The fallback: a cut that fails, then a rewritten story that lands in band.
    g = _ArcStub([dict(early_quotes), _cut_reply(_sents[0]),
                  _repair_reply(in_band, in_quotes)])
    fixed, ainfo = arc_pass(g, early, verbose=False)
    check("arc: when the cut cannot do it, an in-band rewrite is adopted instead",
          ainfo["applied"] is True and fixed.strip() == in_band.strip()
          and ainfo["repair_calls"] == 2, str(ainfo.get("reason")))
    check("arc: the adopted fallback records which strategy won",
          (ainfo.get("rejected") or {}).get("strategy") == "cut",
          str(ainfo.get("rejected")))

    g = _ArcStub([dict(early_quotes), _cut_reply(_sents[0]),
                  {"story": in_band, "arc": dict(in_quotes)}])
    fixed, ainfo = arc_pass(g, early, verbose=False)
    check("arc: the fallback also accepts a rewrite handed back as a parsed object",
          ainfo["applied"] is True and fixed.strip() == in_band.strip(),
          str(ainfo.get("reason")))

    g = _ArcStub(["boom"])
    kept, ainfo = arc_pass(g, early, verbose=False)
    check("arc: an unusable locator reply keeps the draft instead of raising",
          kept == early and ainfo["applied"] is False, str(ainfo.get("reason")))

    g = _ArcStub([{"setup_end": "", "public_beat": "", "turn": "", "landing": ""}])
    kept, ainfo = arc_pass(g, early, verbose=False)
    check("arc: a locator that names no peak keeps the draft",
          kept == early and "no peak" in (ainfo.get("reason") or ""),
          str(ainfo.get("reason")))

    g = _ArcStub([{"setup_end": "a line not in the draft at all",
                   "public_beat": "nor is this one", "turn": "nor this one",
                   "landing": "nor that one"}])
    kept, ainfo = arc_pass(g, early, verbose=False)
    check("arc: quotes that cannot be located are UNVERIFIED, not passed",
          kept == early and ainfo["applied"] is False
          and "could not be located" in (ainfo.get("reason") or ""),
          str(ainfo.get("reason")))

    check("arc: the fixture's sentences are unique, so a cut can be aimed at one",
          len(set(split_sentences(early))) == 30,
          "%d unique" % len(set(split_sentences(early))))

    # The real hazard, taken from a real draft: a short villain admission that also sits
    # inside a longer sentence. Naming the short one must not delete the long one.
    _amb = ("Harbour light filled the room. I did it. The room was cold that morning. "
            "I did it, and it worked. That was the end of it.")
    _amb_kept, _amb_rem, _amb_mis, _amb_flag = arc_cut_apply(_amb, ["did it"])
    check("arc: a fragment sitting inside two DIFFERENT sentences is refused, not guessed",
          _amb_flag == ["did it"] and _amb_rem == [] and _amb_kept == _amb,
          "%s removed=%s" % (_amb_flag, _amb_rem))
    _amb_kept2, _amb_rem2, _amb_mis2, _amb_flag2 = arc_cut_apply(_amb, ["I did it."])
    check("arc: an EXACT sentence match wins over the partial one and is not ambiguous",
          _amb_flag2 == [] and _amb_rem2 == ["I did it."], str(_amb_rem2))
    _amb_kept3, _amb_rem3, _amb_mis3, _amb_flag3 = arc_cut_apply(
        _amb, ["I did it, and it worked."])
    check("arc: a longer quote disambiguates and takes only that sentence",
          _amb_flag3 == [] and len(_amb_rem3) == 1 and "and it worked" in _amb_rem3[0],
          str(_amb_rem3))
    _dup, _dup_rem, _dup_mis, _dup_flag = arc_cut_apply(
        "Harbour light. Nothing else at all. Nothing else at all. The end matters here.",
        ["Nothing else at all."])
    check("arc: byte-identical duplicates collapse, since either removal is the same text",
          len(_dup_rem) == 2 and _dup_flag == [], str(_dup_rem))

    _num_kept, _num_rem, _num_mis, _num_flag = arc_cut_apply(early, [2])
    check("arc: a sentence named by its number is cut",
          _num_rem == [split_sentences(early)[1]] and _num_mis == [] and _num_flag == [],
          str(_num_rem))
    check("arc: a number out of range is reported rather than ignored",
          arc_cut_apply(early, [99])[1] == [] and arc_cut_apply(early, [99])[2] == ["99"],
          str(arc_cut_apply(early, [99])[2:]))
    _s_kept, _s_rem, _s_mis, _s_flag = arc_cut_apply(early, ["3"])
    check("arc: a number arriving as a string cuts the same sentence",
          _s_rem == [split_sentences(early)[2]] and _s_mis == [], str(_s_rem))
    _q_kept, _q_rem, _q_mis, _q_flag = arc_cut_apply(
        early, ["4. " + split_sentences(early)[3]])
    check("arc: a quote that arrives with its number attached still lands",
          _q_rem == [split_sentences(early)[3]] and _q_mis == [] and _q_flag == [],
          str(_q_rem))

    g = _ArcStub([dict(early_quotes), _cut_reply("filler")])
    kept, ainfo = arc_pass(g, early, verbose=False)
    check("arc: a fragment sitting in many sentences is refused as unaimable, live",
          kept == early and "more than one sentence" in (ainfo.get("reason") or "")
          and ainfo.get("ambiguous") == 1, str(ainfo.get("reason")))

    # The third argument is the LOW beat, not the peak: the peak is the turn now, and
    # this fixture's public_beat is the humiliation the cut prompt must protect.
    # No low quote on THIS call: the pair of checks below proves the protected-landmark
    # line appears only when the caller supplies one.
    _csys, _cusr = arc_cut_prompts(
        early, _early_measured,
        locate_quote_in(early, early_quotes["public_beat"])[0],
        protected_tokens(early))
    check("arc: the cut prompt asks for deletions and forbids rewriting",
          "do NOT rewrite it" in _csys and '"delete"' in _cusr)
    _sa = shape_arithmetic()
    check("arc: the writer is given the peak's position in WORDS, from the constants",
          ("%d-word story" % ORIGIN_TARGET_MIN_WORDS) in _sa
          and ("%d-word story" % ORIGIN_MAX_WORDS) in _sa
          and ("aim for about word %d"
               % round((ARC_CLIMAX_MIN_PCT + ARC_CLIMAX_MAX_PCT) / 2.0 / 100.0
                       * ORIGIN_TARGET_MIN_WORDS)) in _sa
          and ("between words %d and %d" % (round(0.60 * ORIGIN_TARGET_MIN_WORDS),
                                            round(0.85 * ORIGIN_TARGET_MIN_WORDS))) in _sa
          and "60-85%" in _sa, _sa[:200])
    _origin_sys2, _ = origin_prompts({}, {}, None)
    check("arc: the shape arithmetic reaches the origin writer's prompt",
          "THE PEAK IN WORDS" in _origin_sys2 and _sa.split("\n- ")[1] in _origin_sys2)
    check("arc: the other accounts are not handed the origin's shape",
          "THE PEAK IN WORDS" not in villain_pov_prompts({}, "draft", None)[0]
          and "THE PEAK IN WORDS" not in bystander_pov_prompts({}, "draft", None, None)[0])

    _t_sys, _t_usr = arc_cut_prompts(
        early, _early_measured,
        locate_quote_in(early, early_quotes["public_beat"])[0],
        protected_tokens(early), "",
        low_quote=early_quotes["public_beat"])
    check("arc: the cut prompt names the low beat as untouchable",
          "never name the powerlessness beat" in _t_usr
          and early_quotes["public_beat"][:40] in _t_usr, _t_usr[-500:])
    check("arc: no low-beat line when the caller has no low quote",
          "never name the powerlessness beat" not in _cusr)

    check("arc: the cut prompt tells the writer to name a sentence by its number",
          "cannot be mis-copied" in _csys, _csys[-400:])
    _c1 = split_sentences(early)[0]
    check("arc: the cut prompt CONTAINS the story itself, numbered",
          ("1. " + _c1) in _cusr and split_sentences(early)[5] in _cusr, _cusr[:400])
    check("arc: the cut prompt asks for numbers in the reply",
          '"delete": [7, 12]' in _cusr and "Name each sentence by its NUMBER" in _cusr)
    check("arc: the cut prompt names the anchor words it must not delete",
          "$45,000" in _csys)
    check("arc: the cut prompt gives the shortened length as two numbers",
          str(round(0.70 * len(early.split()))) in _cusr
          and str(round(1.30 * len(early.split()))) in _cusr, _cusr[:400])
    check("arc: the cut prompt says to keep the closing question sentence",
          "never name that sentence" in _cusr)
    _csys2, _cusr2 = arc_cut_prompts(early, _early_measured,
                                     _early_measured["positions"]["climax"],
                                     protected_tokens(early), "named 2 sentences that "
                                     "are not in the draft")
    check("arc: a refused cut is retried with the reason attached",
          "THE PREVIOUS LIST WAS REFUSED" in _cusr2
          and "not in the draft" in _cusr2)
    _late_cut_sys, _late_cut_usr = arc_cut_prompts(
        early, {"positions": {"hook_end": 5.0, "climax": 92.0, "landing": 96.0}}, 92.0)
    check("arc: a LATE peak is sent to the escalation, an EARLY one to the aftermath",
          "ESCALATION" in _late_cut_usr and "AFTERMATH" in _cusr)

    check("arc: acceptance needs the peak in band and the landing after it",
          arc_accept_ok({"verified": True, "climax_in_band": True,
                         "landing_after_climax": True}) is True
          and arc_accept_ok({"verified": True, "climax_in_band": False,
                             "landing_after_climax": True}) is False
          and arc_accept_ok({"verified": True, "climax_in_band": True,
                             "landing_after_climax": False}) is False)
    check("arc: acceptance tolerates a late setup that cutting cannot fix",
          arc_accept_ok({"verified": True, "climax_in_band": True, "hook_early": False,
                         "landing_after_climax": True}) is True
          and arc_shape_ok({"verified": True, "climax_in_band": True,
                            "hook_early": False, "landing_after_climax": True}) is False)
    check("arc: the shape test refuses to pass an unverified arc",
          arc_shape_ok({"verified": False, "climax_in_band": True, "hook_early": True,
                        "landing_after_climax": True}) is False)
    check("arc: the shape test needs the setup early as well as the peak in band",
          arc_shape_ok({"verified": True, "climax_in_band": True, "hook_early": False,
                        "landing_after_climax": True}) is False)
    check("arc: the shape test needs the landing after the peak",
          arc_shape_ok({"verified": True, "climax_in_band": True, "hook_early": True,
                        "landing_after_climax": False}) is False)

    _story_prose = "I kept the receipt. " * 4
    _parsed, _pquotes = split_arc_reply(
        _story_prose + "\n\n" + ARC_REPLY_MARKER + "\n"
        + '{"setup_end": "a", "public_beat": "b", "turn": "c", "landing": "d"}')
    check("arc: a prose reply is split into the story and its four quotes",
          _parsed.strip() == _story_prose.strip()
          and _pquotes.get("public_beat") == "b", str(_pquotes))
    _parsed, _pquotes = split_arc_reply(_story_prose)
    check("arc: a reply with no marker is story-only, so its quotes are unverified",
          _parsed.strip() == _story_prose.strip() and _pquotes == {})
    _parsed, _pquotes = split_arc_reply('{"story": "one line", "arc": {"turn": "t"}}')
    check("arc: a bare JSON reply still parses",
          _parsed == "one line" and _pquotes.get("turn") == "t", repr((_parsed, _pquotes)))
    check("arc: an empty reply parses to nothing rather than raising",
          split_arc_reply("") == ("", {}))

    _lsys, _lusr = arc_locator_prompts(early)
    check("arc: the locator is asked for the four quotes and told the peak is the public beat",
          all(k in _lsys for k in ARC_QUOTE_KEYS) and "PEAK OF THE STORY" in _lsys
          and "do not edit it" in _lsys)
    check("arc: the locator is handed the draft itself",
          early[:60] in _lusr)
    _rsys, _rusr = arc_repair_prompts(early, _early_measured,
                                      _early_measured["positions"]["climax"],
                                      protected_tokens(early))
    check("arc: the repair prompt states the measured peak and the band",
          ("%.1f%%" % _early_measured["positions"]["climax"]) in _rusr
          and "%.0f" % ARC_CLIMAX_MIN_PCT in _rusr
          and "%.0f" % ARC_CLIMAX_MAX_PCT in _rusr, _rusr[:220])
    check("arc: the repair prompt names the measured setup overrun",
          ("%.1f%%" % _early_measured["positions"]["hook_end"]) in _rusr, _rusr[:220])
    check("arc: the repair prompt forbids inventing a later peak",
          "never move a landmark by ADDING story" in _rsys)
    check("arc: the repair prompt asks for prose plus a marked quotes block",
          ARC_REPLY_MARKER in _rusr and "plain prose" in _rusr)
    check("arc: the repair prompt names the anchors that must survive",
          "$45,000" in _rusr and "ANCHORS THAT MUST STILL BE IN YOUR REWRITE" in _rusr)
    check("arc: the repair prompt states the word targets, not just the percentages",
          "must be finished by word" in _rusr and "near word" in _rusr)
    _rsys2, _rusr2 = arc_repair_prompts(_arc_draft(70.0, 10.0)[0],
                                        {"positions": {"hook_end": 10.0,
                                                       "climax": 45.0,
                                                       "landing": 80.0}},
                                        45.0, {"$45,000"})
    _w = len(_arc_draft(70.0, 10.0)[0].split())
    check("arc: the repair prompt gives the length as two numbers, counted",
          str(round(0.70 * _w)) in _rusr2 and str(round(1.30 * _w)) in _rusr2,
          _rusr2[:400])
    check("arc: the repair prompt says to cut whole sentences and keep the anchor ones",
          "CUT WHOLE SENTENCES" in _rusr2
          and "keep those sentences exactly as they are" in _rusr2)
    check("arc: an EARLY peak is sent to the aftermath, not the front",
          "Cut the AFTERMATH" in _rusr and "Do NOT shorten what comes BEFORE the peak"
          in _rusr)
    _late_arc = {"positions": {"hook_end": 8.0, "climax": 92.0, "landing": 96.0}}
    _lsys2, _lusr2 = arc_repair_prompts(early, _late_arc, 92.0, {"$45,000"})
    check("arc: a LATE peak is sent to the climb in front of it",
          "Compress the escalation that runs IN FRONT" in _lusr2)
    _qs = {"positions": {"hook_end": 40.0, "climax": 70.0, "landing": 90.0}}
    _qsys, _qusr = arc_repair_prompts(early, _qs, 70.0, {"$45,000"})
    check("arc: a setup overrun is sent to the setup",
          "Compress the SETUP" in _qusr)
    _psys, _puser = arc_repair_prompts(early, _early_measured,
                                       _early_measured["positions"]["climax"],
                                       {"$45,000"}, "rewrite dropped ['$120']")
    check("arc: a retry prompt carries the previous refusal verbatim",
          "THE PREVIOUS ATTEMPT WAS REFUSED" in _puser and "$120" in _puser)

    _ok_reason, _ok_arc, _ = arc_verdict(in_band, in_quotes,
                                        sf_protected := protected_tokens(early),
                                        len(early.split()))
    check("arc: the verdict adopts a rewrite that keeps every anchor and lands in band",
          _ok_reason == "" and _ok_arc["climax_in_band"] is True, _ok_reason)
    _r, _, _ = arc_verdict("", in_quotes, protected_tokens(early), len(early.split()))
    check("arc: the verdict refuses an empty rewrite", _r == "empty rewrite", _r)
    _r, _, _ = arc_verdict(in_band.replace("$45,000", "money"), in_quotes,
                           protected_tokens(early), len(early.split()))
    check("arc: the verdict refuses a rewrite that dropped an anchor",
          "dropped" in _r, _r)
    _r, _, _ = arc_verdict("Neither of these. Nor that one.", in_quotes,
                           protected_tokens(early), len(early.split()))
    check("arc: a reply far too short is refused for its length, not for its anchors",
          "changed length" in _r, _r)
    _r, _, _ = arc_verdict(early, early_quotes, protected_tokens(early),
                           len(early.split()))
    check("arc: the verdict refuses a rewrite whose shape did not move",
          "still wrong" in _r, _r)
    _r, _, _ = arc_verdict(in_band, {"setup_end": "x", "public_beat": "y", "turn": "z",
                                     "landing": "w"}, protected_tokens(early),
                           len(early.split()))
    check("arc: the verdict refuses a rewrite whose quotes cannot be located",
          "could not be located" in _r, _r)
    check("arc: the peak is measured on the turn, not on the humiliation beat",
          "turns back in the" in _lsys and "THIS IS THE PEAK OF THE STORY" in _lsys
          and "LOW POINT" in _lsys
          and _arc_map({"turn": "T", "public_beat": "H"})["climax_quote"] == "T")

    # The full family run below uses _StubGenerator, whose chat_json hands back prose.
    # A locator that cannot be used must leave the draft alone, not break the run.

    # full family run
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "family"
        stub = _StubGenerator("Eleven years. Then it hit me. " + "word " * 600)
        # Asked for explicitly: the default is one follow-up account, and this fixture
        # exists to keep the TWO-account family (both POVs, both audits) covered.
        manifest = run_family(stub, "corporate_injustice", out, premise=first, verbose=False,
                              povs=("villain", "bystander"))
        for fname in ("bible.json", "origin.md", "villain_pov.md", "bystander_pov.md",
                      "critique.json"):
            check(f"writes {fname}", (out / fname).exists())
        import inspect
        _default_povs = tuple(inspect.signature(run_family).parameters["povs"].default)
        check("the default family is the narrator's account and the villain's",
              _default_povs == ("villain",), str(_default_povs))
        check("bible json round-trips",
              json.loads((out / "bible.json").read_text(encoding="utf-8"))["family_title"]
              == "Test Family")
        crit = json.loads((out / "critique.json").read_text(encoding="utf-8"))
        check("critique carries the local audit", "local_audit" in crit)
        check("critique keeps its own scores", crit["scores"]["safety"] == 10)
        # The critic's verdict still lands in the manifest, but it no longer travels
        # alone: a family outside its length contract cannot be publishable, however
        # generous the model was. The stub writes fifteen-word accounts, so this
        # family is exactly the case the gate exists for.
        check("manifest records the critic's verdict",
              manifest["overall"] == 8.5, str(manifest.get("overall")))
        check("manifest withholds publishable from a family outside its contract",
              manifest["publishable"] is False
              and manifest.get("publishable_blocked_by") == ["length_contract"]
              and manifest.get("publishable_withheld") is True,
              str(manifest.get("publishable_blocked_by")))
        check("arc: a family whose locator reply is unusable still records the check",
              isinstance(manifest.get("arc_check"), dict)
              and manifest["arc_check"].get("applied") is False,
              str(manifest.get("arc_check")))
        check("manifest records the premise", manifest["premise_summary"] == summary_line(first))
        check("origin audit flags the planted phrase",
              manifest["origin_audit"]["stock_phrase_total"] >= 1)
        # The stub's origin is far below ORIGIN_MIN_WORDS, so the length guard adds an
        # optional "origin:length" call. Filtered rather than pinned, or this fixture
        # breaks every time the contract changes.
        _stages = [t for t in stub.seen_tags if not str(t).endswith(":length")
                   and not str(t).endswith(":continuity")]
        # The arc locator is part of a family run now. The stub's reply to it is prose,
        # so it is recorded as unusable and no arc:repair call follows - which is also
        # the behaviour that keeps a bad locator from costing a family its draft.
        check("all six stages ran",
              _stages == ["bible", "origin", "arc:locate", "villain-pov", "bystander-pov",
                          "titles", "critique"],
              str(stub.seen_tags))
        check("the titles are written beside the stories",
              (out / "titles.json").exists())
        check("the manifest records the titles",
              bool(((manifest.get("titles") or {}).get("final") or {}).get("origin")),
              str(manifest.get("titles")))
        stub2 = _StubGenerator("clean text. no stock here.")
        run_family(stub2, "boss_humiliation", Path(tmp) / "villain-only",
                   premise=build_premise("boss_humiliation", {}, random.Random(1)),
                   povs=("villain",), verbose=False)
        check("povs filter skips the bystander",
              not (Path(tmp) / "villain-only" / "bystander_pov.md").exists())
        check("povs filter still ran 5 stages",
              len([t for t in stub2.seen_tags if not str(t).endswith(":length")
                   and not str(t).endswith(":continuity")]) == 5,
              str(stub2.seen_tags))
        _no_t = _StubGenerator("clean text. no stock here.")
        run_family(_no_t, "boss_humiliation", Path(tmp) / "no-titles",
                   premise=build_premise("boss_humiliation", {}, random.Random(2)),
                   titles=False, verbose=False)
        check("titles can be switched off",
              "titles" not in _no_t.seen_tags
              and not (Path(tmp) / "no-titles" / "titles.json").exists(),
              str(_no_t.seen_tags))
        # A rejected repair must not take the MANDATORY landing down with it. This is
        # the reproduction, driven through the real run_family path with no API calls:
        # the repair drops a protected price while adding the closing question, so it
        # is vetoed whole - and the question has to survive the veto. Measured on a
        # 120b family where the repair fixed 3 violations including the landing, was
        # vetoed for one lost price, and the origin shipped with no landing at all.
        class _LossyRepairStub(_StubGenerator):
            def __init__(self, draft, repair_reply):
                super().__init__(draft)
                self.repair_reply = repair_reply

            def chat(self, system, user, **kw):
                if kw.get("tag") == "origin:repair":
                    self.seen_tags.append("origin:repair")
                    return self.repair_reply
                return super().chat(system, user, **kw)

        _draft_body = ("Eleven years. Then it hit me. It came at me like a freight "
                       "train. The ticket was #8421 and Maya signed it on March 3. "
                       "I kept the receipt. Rafael denied the leak. The compressor "
                       "seal arrived on the 28th. ")
        _draft_body += "The yard stayed quiet and the gate stayed shut. " * 60
        # The reply fixes the simile and adds the landing, but loses a protected price.
        _repair_body = (_draft_body.replace("like a freight train", "and said my name")
                        .replace("#8421", "the ticket")).rstrip()
        _repair_body += "\n\nWould you have stayed quiet?"
        _lossy = _LossyRepairStub(_draft_body, _repair_body)
        _lman = run_family(_lossy, "corporate_injustice", Path(tmp) / "landing",
                           premise=first, verbose=False, titles=False)
        _lrep = (_lman.get("repair") or {}).get("origin") or {}
        check("landing: the body rejection still rejects the body",
              not _lrep.get("applied") and "dropped" in (_lrep.get("reason") or ""),
              str(_lrep))
        check("landing: the rejected repair still gives up its question",
              bool((_lrep.get("landing") or {}).get("salvaged")), str(_lrep))
        check("landing: the written origin lands on the question",
              _lman["origin_audit"]["has_closing_question"]
              and closing_question_stats(
                  (Path(tmp) / "landing" / "origin.md").read_text(encoding="utf-8")
              )["has_question"],
              str(_lman["origin_audit"].get("last_sentence")))
        check("landing: the salvaged line is the story's own question",
              closing_question_stats(
                  (Path(tmp) / "landing" / "origin.md").read_text(encoding="utf-8")
              )["question"] == "Would you have stayed quiet?",
              str(_lman["origin_audit"].get("closing_question")))

        # dry run must spend nothing
        stub3 = _StubGenerator("x")
        run_family(stub3, "corporate_injustice", Path(tmp) / "dry", premise=first,
                   dry_run=True, verbose=False)
        check("dry run makes no API calls", stub3.seen_tags == [], str(stub3.seen_tags))
        check("dry run still writes the prompt",
              (Path(tmp) / "dry" / "prompt_bible.txt").exists())

    # ------------------------------------------------------------------
    # villain remorse: the account must own the wrong, not retract it
    # ------------------------------------------------------------------
    # Three real excuses. The third used to read "I keep the folder on my desk.",
    # which is the defect this scorer change removes: a state is not an excuse.
    _v_old = ("I felt a flicker of guilt, but I also felt the weight of my own "
              "expectations. I told myself the money was for her future. "
              "I had to keep the ledger balanced. I just wanted the numbers to "
              "look clean. "
              "I admitted I had leaned on her too hard.")
    _vr = remorse_stats(_v_old)
    check("remorse: a retraction in place is not an admission",
          _vr["defused_own_sentences"] == 1, str(_vr))
    check("remorse: counts the one clean admission",
          _vr["own_sentences"] == 1, str(_vr))
    check("remorse: counts the excuses", _vr["justify_sentences"] >= 3, str(_vr))
    check("remorse: a justify-heavy account has excess excuses",
          _vr["excess_excuses"] > 0, str(_vr))
    check("remorse: only the villain tag counts it",
          violation_count(audit_text(_v_old), "villain_pov")
          > violation_count(audit_text(_v_old), ""))
    # The origin tag now carries its own backstory penalty as well, so the claim is
    # "no REMORSE penalty" rather than "no penalty at all".
    check("remorse: the origin tag carries no remorse penalty",
          violation_count(audit_text(_v_old), "origin")
          - violation_count(audit_text(_v_old), "")
          == question_penalty(audit_text(_v_old))
          + backstory_penalty(audit_text(_v_old)))
    _v_new = ("I knew the role was hers when I sent that email. That was wrong. "
              "I told myself the unit needed me more. I admitted I had leaned on her.")
    _vn = remorse_stats(_v_new)
    check("remorse: a clean admission is counted as owned",
          _vn["own_sentences"] == 2, str(_vn))
    check("remorse: no retraction in the corrected version",
          _vn["defused_own_sentences"] == 0, str(_vn))
    check("remorse: corrected version has no excess excuses",
          _vn["excess_excuses"] == 0, str(_vn))
    # The spine: admission -> excuses -> admission. Totals cannot see order.
    _spine_good = ("I stole from my own sister for ten years. I knew it was wrong. "
                   "I told myself she would never notice. You don't understand how "
                   "complicated it was. She deserved it for what she did to me. "
                   "The money is going back. I took from her because I could, and "
                   "I am the one who did it.")
    _sp_g = remorse_stats(_spine_good)
    check("spine: an admission opens the account",
          _sp_g["shape_opens_on_admission"], str(_sp_g))
    check("spine: an admission closes the account",
          _sp_g["shape_closes_on_admission"], str(_sp_g))
    check("spine: nothing is excused before the first admission",
          _sp_g["shape_excuses_before_admission"] == 0, str(_sp_g))
    check("spine: two different excuse registers are counted",
          _sp_g["shape_registers"] >= 2, str(_sp_g))
    check("spine: a bookended account earns no penalty",
          remorse_shape_penalty(_sp_g) == 0, str(_sp_g))
    _spine_bad = ("She had it coming. Anyone would have done the same in my "
                  "shoes. Sometimes the strong have to act. I told myself the "
                  "family needed this. It was complicated. "
                  "I stole from my own sister for ten years.")
    _sp_b = remorse_stats(_spine_bad)
    check("spine: a defence-first account does not open on an admission",
          not _sp_b["shape_opens_on_admission"], str(_sp_b))
    check("spine: excuses landing before the first admission are counted",
          _sp_b["shape_excuses_before_admission"] >= 1, str(_sp_b))
    check("spine: a defence-first account is penalised",
          remorse_shape_penalty(_sp_b) > 0, str(_sp_b))
    check("spine: an all-one-kind account is penalised for thin excuses",
          remorse_shape_penalty({"shape_opens_on_admission": True,
                                 "shape_closes_on_admission": True,
                                 "shape_excuses_before_admission": 0,
                                 "shape_registers": 1}) == 1)
    check("spine: an older audit record without shape keys is not penalised",
          remorse_shape_penalty({"own_sentences": 2}) == 0)
    # The exact wording a 120b draft used, which the detector previously missed.
    _v_120b = ("I stole the credit for the volunteer rota. "
               "I knew I was crossing a line. "
               "I told myself the board needed a win. "
               "I wasn't the first to take credit for a team effort. "
               "I still have the promotion on the horizon, but I also carry the "
               "knowledge that I crossed a line to get there.")
    _v_120 = remorse_stats(_v_120b)
    check("spine: 'I knew I was crossing a line' counts as an admission",
          _v_120["own_sentences"] >= 2, str(_v_120))
    check("spine: an ending that admits and retracts is caught",
          _v_120["shape_ends_defused"], str(_v_120))
    check("spine: a self-retracting ending earns a penalty",
          remorse_shape_penalty(_v_120) > 0, str(_v_120))
    check("spine: 'I wasn't the first' is recognised as a register",
          "in_my_shoes" in _v_120["shape_register_names"], str(_v_120))
    check("spine: the brief names the self-retracting ending",
          any("takes it back" in i
              for i in remorse_shape_issues(_v_120)))
    # The exact wording a 20b draft used.
    _v_20b = ("I was the one who pulled the plug on the grant proposal. "
              "I know that. I did it. "
              "I did it to keep the partnership profitable. "
              "I had to show that I could be decisive. "
              "I still own the consulting firm. "
              "I did what I had to do.")
    _v_20 = remorse_stats(_v_20b)
    check("spine: 'I did it.' counts as an admission",
          _v_20["own_sentences"] >= 3, str(_v_20))
    check("spine: 'I had to show' is recognised as the power register",
          "power" in _v_20["shape_register_names"], str(_v_20))
    check("spine: 'I still own' is recognised as the power register",
          _v_20["shape_registers"] >= 1, str(_v_20))
    check("spine: ending on an excuse is caught even with an admission nearby",
          _v_20["shape_ends_on_excuse"], str(_v_20))
    check("spine: an excuse for a closing line earns a penalty",
          remorse_shape_penalty(_v_20) >= 1, str(_v_20))
    check("spine: the brief names the excusing closing line",
          any("LAST sentence is an excuse" in i
              for i in remorse_shape_issues(_v_20)))
    check("spine: a self-retracting ending is not also counted as an excuse",
          not remorse_stats(_v_120b)["shape_ends_on_excuse"], str(_v_120))
    check("remorse: the brief names the retraction",
          any("cancel" in i for i in repair_brief(audit_text(_v_old), "villain_pov")))
    check("remorse: the brief stays silent for a non-villain tag",
          not any("cancel" in i
                  for i in repair_brief(audit_text(_v_old), "origin")))
    _v_none = ("I needed the money. I told myself she could afford it. I keep the "
               "ledger closed.")
    check("remorse: an account with nothing owned is a violation",
          violation_count(audit_text(_v_none), "villain_pov")
          > violation_count(audit_text(_v_none), ""))
    check("remorse: the brief demands a confession when none exists",
          any("never admits" in i
              for i in repair_brief(audit_text(_v_none), "villain_pov")))
    _v_deny = ("I told myself she could afford it. I didn't feel guilty. "
               "I felt relief.")
    _vd = remorse_stats(_v_deny)
    check("remorse: refusing the feeling is counted",
          _vd["guilt_denial_sentences"] == 1, str(_vd))
    # Compared against the untagged draft, not the origin: the origin tag now carries
    # its own penalties and made this comparison measure the wrong thing.
    check("remorse: a denial is a villain violation",
          violation_count(audit_text(_v_deny), "villain_pov")
          > violation_count(audit_text(_v_deny), ""))
    check("remorse: the shortfall is non-zero with no admission",
          remorse_shortfall(audit_text(_v_deny)) >= 2, str(_vd))
    _v_spine = ("I knew the role was hers when I sent that email. That was wrong. "
                "Anyone would have done the same in my position. You don't "
                "understand how long I carried that team. I admitted I had "
                "leaned on her.")
    _v_sp = remorse_stats(_v_spine)
    check("remorse: the shortfall is zero once the wrong is owned and bookended",
          remorse_shortfall(audit_text(_v_spine)) == 0, str(_v_sp))
    check("remorse: owning the wrong without the spine is still short",
          remorse_shortfall(audit_text(_v_new)) > 0, str(_vn))
    check("remorse: the remorse pass names the refusal",
          any("refuse remorse" in i
              for i in remorse_issues(audit_text(_v_deny))))
    _v_real = ("I didn't just let Lena miss a shift. I let her miss a shift "
               "because I needed a break. I told myself she could afford it.")
    check("remorse: a plain statement of the act counts as owning it",
          remorse_stats(_v_real)["own_sentences"] >= 1,
          str(remorse_stats(_v_real)))
    # --- the act-admission signal, grounded in the family's own words --------------
    # The defect: the writer is told to name the act IN ITS OWN WORDS, and the scorer
    # knew 43 confessional phrasings. Measured on the live library, 20 of 43 accounts
    # were scored "never admits the wrong" - and the newest one opens AND closes on
    # "I flooded the bathroom on purpose", the exact spine the rule asks for.
    _bible_flood = {
        "the_injustice": "she began leaving the bathtub running until the floor was "
                         "ankle-deep every single morning",
        "villains_secret": "she left the tap running to mask the sound of water "
                           "dripping from the ceiling",
        "premise_summary": "my brother's girlfriend floods the bathroom floor every "
                           "morning",
        "family_title": "The Flooded Flat",
        "escalation_ladder": ["Asked her politely to turn off the tap"],
    }
    _v_act = ("I flooded the bathroom on purpose. I was protecting my sanity. "
              "I told myself anyone in my shoes would have done the same.")
    _va = audit_text(_v_act, bible=_bible_flood)
    check("acts: a named act counts without any confessional phrase",
          _va["own_sentences"] >= 1, str(_va))
    check("acts: the named act opens the account",
          _va["shape_opens_on_admission"], str(_va))
    check("acts: two stated thoughts are two registers",
          _va["shape_registers"] >= 2, str(_va))
    check("acts: with no bible there is no act signal at all",
          audit_text(_v_act)["own_sentences"] == 0, str(audit_text(_v_act)))
    check("acts: a reaction is not an act",
          audit_text("I walked away, feeling the weight of the room shift.",
                     bible=_bible_flood)["own_sentences"] == 0)
    check("acts: a negated sentence is not an act",
          audit_text("I didn't flood the bathroom on purpose.",
                     bible=_bible_flood)["own_sentences"] == 0)
    check("acts: a copula with an adverb is not an act",
          audit_text("I'd always been the invisible hand in that office.",
                     bible=_bible_flood)["own_sentences"] == 0)
    check("acts: narrative that merely shares a word is not an act",
          audit_text("I called the senior partner.",
                     bible=_bible_flood)["own_sentences"] == 0)

    # --- the registers, counted by MEANING rather than by 58 fixed phrases ---------
    # The writer is told the registers are "the THOUGHT, never the wording", and the
    # scorer counted the wording: 32 of 43 accounts failed the two-register gate.
    check("registers: an excuse in the writer's own words counts",
          excuse_registers("Everyone called me selfish, but I was protecting my sanity.")
          == ["high_road"],
          str(excuse_registers("Everyone called me selfish, but I was protecting "
                               "my sanity.")))
    check("registers: a negated register is not counted",
          excuse_registers("I didn't think she deserved to lose her job.") == [],
          str(excuse_registers("I didn't think she deserved to lose her job.")))
    check("registers: the mandated closing question is not an excuse",
          excuse_registers("What would you do if protecting yourself meant stepping "
                           "on family?") == [])
    check("registers: one sentence makes one excuse move",
          excuse_registers("I needed to remind everyone who was in charge.")
          == ["power"],
          str(excuse_registers("I needed to remind everyone who was in charge.")))
    check("registers: the phrase table the title audit reads is unchanged",
          sum(len(pats) for _n, pats in _EXCUSE_PHRASES) == 58
          and len(_EXCUSE_PHRASES) == 5, str(len(_EXCUSE_PHRASES)))

    # --- the justify bucket, judged by meaning -------------------------------------
    # The defect: 45 of the 107 sentences this bucket caught were narration, because
    # "I still", "I keep" and "I liked how" are wording with no move behind them.
    check("justify: possession is not an excuse",
          justify_sentence("I still have my shell company.") == [],
          str(justify_sentence("I still have my shell company.")))
    check("justify: narration is not an excuse",
          justify_sentence("I still drive past the loading dock.") == [])
    check("justify: a state is not an excuse",
          justify_sentence("I keep the policy document on my desk.") == [])
    check("justify: self-interest in the writer's own words counts",
          justify_sentence("Correcting it would have cut my bonus, so I let it sit.")
          == ["self_interest"],
          str(justify_sentence("Correcting it would have cut my bonus, so I let it sit.")))
    check("justify: money as an outcome rather than a reason is not an excuse",
          justify_sentence("My next contract paid me $95,000 a year.") == [])
    check("justify: money as the reason via a dependence cue counts",
          justify_sentence("And my bonus depended on that metric.")
          == ["self_interest"],
          str(justify_sentence("And my bonus depended on that metric.")))
    check("justify: a money word with no reason cue is still not an excuse",
          justify_sentence("My metrics stayed green all quarter.") == [])

    # --- the family record's atomic write, under a transient Windows file lock -----
    # Measured on this machine: --selftest aborted 5 runs in 6 with PermissionError
    # from os.replace, because an external handle held the freshly written .part file.
    # The move is retried, and only a lock that outlasts every attempt falls back.
    with tempfile.TemporaryDirectory() as _wtmp:
        _wdir = Path(_wtmp)
        _real_replace = _OS_REPLACE
        try:
            # A transient lock: the first two moves fail, the third succeeds.
            _flaky_state = {"n": 0}

            def _flaky(src, dst, _st=_flaky_state):
                _st["n"] += 1
                if _st["n"] <= 2:
                    raise PermissionError(5, "Access is denied")
                return _real_replace(src, dst)

            globals()["_OS_REPLACE"] = _flaky
            save_family_file(_wdir, {"seed": 1})
            check("atomic write: a transient file lock is retried, not fatal",
                  _flaky_state["n"] == 3
                  and (_wdir / RESUME_FILE).exists()
                  and not (_wdir / (RESUME_FILE + ".part")).exists(),
                  "attempts=%d" % _flaky_state["n"])
            check("atomic write: the record survives the retry",
                  read_family_file(_wdir).get("seed") == 1,
                  str(read_family_file(_wdir)))
            # A lock that never releases: the fallback writes the record instead of
            # raising, and still cleans up the temp file.
            def _stuck(src, dst):
                raise PermissionError(5, "Access is denied")

            globals()["_OS_REPLACE"] = _stuck
            save_family_file(_wdir, {"seed": 2})
            check("atomic write: a permanent lock falls back instead of raising",
                  read_family_file(_wdir).get("seed") == 2,
                  str(read_family_file(_wdir)))
            check("atomic write: the fallback still removes the temp file",
                  not (_wdir / (RESUME_FILE + ".part")).exists())
        finally:
            globals()["_OS_REPLACE"] = _real_replace

    # The write primitive itself, for the artefacts that are not moved into place.
    with tempfile.TemporaryDirectory() as _wdir2:
        _wpath2 = Path(_wdir2) / "origin.md"
        _real_write = _os_write
        try:
            _wstate = {"attempts": 0}

            def _flaky_write(_p, _t, _st=_wstate):
                _st["attempts"] += 1
                if _st["attempts"] <= 2:
                    raise PermissionError(5, "Access is denied")
                return _real_write(_p, _t)

            globals()["_os_write"] = _flaky_write
            _write(_wpath2, "the artefact")
            check("atomic write: a locked artefact write is retried, not fatal",
                  _wstate["attempts"] == 3
                  and _wpath2.read_text(encoding="utf-8") == "the artefact",
                  "attempts=%d" % _wstate["attempts"])
            _wcount = {"n": 0}

            def _stuck_write(_p, _t, _st=_wcount):
                _st["n"] += 1
                raise PermissionError(5, "Access is denied")

            globals()["_os_write"] = _stuck_write
            _raised = False
            try:
                _write_text_retry(_wpath2, "never lands")
            except PermissionError:
                _raised = True
            check("atomic write: a write lock that never releases raises at the limit",
                  _raised and _wcount["n"] == _WRITE_ATTEMPTS,
                  "attempts=%d" % _wcount["n"])
        finally:
            globals()["_os_write"] = _real_write
    check("justify: a typographic apostrophe still matches",
          justify_sentence("I didn\u2019t know she had an HR email.") == ["no_knowledge"],
          str(justify_sentence("I didn\u2019t know she had an HR email.")))
    check("justify: someone else's quoted excuse is not the speaker's",
          justify_sentence("He said, \u201cI didn\u2019t know Luis was doing this.\u201d") == [])
    check("justify: the mandated closing question is not an excuse",
          justify_sentence("Did I just steal credit, or did I protect the company?") == [])
    check("justify: the exact-phrasing table is untouched for the title audit",
          len(_JUSTIFY_PATTERNS) == 31, str(len(_JUSTIFY_PATTERNS)))
    _bible_min = {"villain": {"name": "Rex"}, "the_injustice": "the pay never came",
                  "escalation_ladder": ["a", "b"], "villains_secret": "the template"}
    _sys_vp = villain_pov_prompts(_bible_min, "origin text goes here", None)[0]
    check("villain prompt bans denying the feeling",
          "never deny the feeling" in _sys_vp)
    check("villain prompt demands the confession up front",
          "THEY OPEN BY ADMITTING" in _sys_vp)
    check("villain prompt demands an owned admission",
          "no excuse" in _sys_vp)
    check("villain prompt bans the in-place retraction",
          "NEVER cancel a remorse beat" in _sys_vp)
    check("villain prompt no longer asks for a half-hearted admission",
          "half-heartedly" not in _sys_vp)
    check("villain prompt no longer says remorse is never owned",
          "never fully owned" not in _sys_vp)

    # --- titles ---------------------------------------------------------
    _t_good = {"origin": "I paid my sister's rent for seven years, and the court made her repay me",
               "villain": "I let her cover my shifts because I was drowning; it cost me "
                          "my job",
               "bystander": "I heard about it in the hallway and said nothing"}
    _t_ok = title_audit(_t_good)
    check("titles: a well-formed set passes", _t_ok["ok"], str(title_issues(_t_ok)))
    check("titles: a clean set has a zero shortfall", title_shortfall(_t_ok) == 0)
    check("titles: the narrator's title is scored for first person",
          _t_ok["origin"]["first_person"] is True)
    _t_noend = title_audit({**_t_good,
                            "origin": "I paid the rent for years and my landlord ignored it"})
    check("titles: a title that names no ending is sent back",
          _t_noend["origin"]["ok"] is False, str(_t_noend["origin"]))
    check("titles: the missing ending is named for the repair call",
          any("never says how it ended" in i for i in title_issues(_t_noend)))

    check("titles: a loss or a family turning counts, but only on the other side",
          all(any(re.search(p, t, re.I) for p in _TITLE_OUTCOME_RES) for t in (
              "and he lost his job over it", "and our family cut him off"))
          and not any(re.search(p, "I lost my job over it", re.I)
                      for p in _TITLE_OUTCOME_RES))
    check("titles: lost trust counts as what it cost them",
          any(re.search(p, "and nobody trusts me now", re.I) for p in _TITLE_COST_RES))

    _one = {"origin": "The regulator ordered the builder to fund the repair and pay me "
                      "$2,500."}
    _others = [("the rant family", {"narrator": {"name": "Maya"},
                                    "vindication": "the city fined her $3,500"})]
    _stray = title_truth_issues(
        {"origin": "My landlord cut the Wi-Fi, so I got the city to fine her $3,500"},
        _one, None, _others)
    check("titles: a title carrying another family's money and story is sent back",
          _stray.get("origin")
          and any("3,500" in i for i in _stray["origin"])
          and any("city" in i for i in _stray["origin"]), str(_stray))
    check("titles: a title carrying its own family's facts passes",
          not title_truth_issues(
              {"origin": "My claim was refused as cosmetic, and the regulator made them pay"},
              _one, None, _others))

    _same = title_frames({("f%d" % i): {"villain": "I forged it because rent rose, "
                                                   "and it cost me my job"}
                          for i in range(9)})
    check("titles: nine families closing the same way are flagged by the set check",
          _same["ok"] is False and "villain" in _same["repeated"], str(_same["repeated"]))
    _mixed = title_frames({
        "a": {"villain": "I forged it because rent rose, and it cost me my job"},
        "b": {"villain": "I forged it because rent rose, and I lost my job"},
        "c": {"villain": "I forged it because rent rose, and nobody trusts me"},
        "d": {"villain": "I forged it because rent rose, and I owe $3,500"}})
    check("titles: four different closings pass the set check", _mixed["ok"] is True)

    _watchers = title_frames({
        ("w%d" % i): {"bystander": "I watched the %s from across the yard" % thing}
        for i, thing in enumerate(("delivery", "tow", "parcel", "flood", "eviction",
                                   "christening", "laundry", "router", "warranty"))})
    check("titles: nine onlooker titles opening the same way are flagged by the set check",
          _watchers["ok"] is False and "bystander" in _watchers["repeated"],
          str(_watchers["repeated"]))
    check("titles: the onlooker's frame is the lead-in to the watching, not its object",
          set(_watchers["frames"]["bystander"]) == {"i watched"},
          str(_watchers["frames"]["bystander"]))
    _spread = title_frames({
        "a": {"bystander": "Ethan shoved the note onto her desk and we all watched"},
        "b": {"bystander": "Raj carried the dog out and we sat at the table"},
        "c": {"bystander": "I stood in the yard when the beds flooded"},
        "d": {"bystander": "I kept my mouth shut while he read the poem"},
        "e": {"bystander": "At the desk I heard her blame him for the parcel"},
        "f": {"bystander": "I looked up from my desk and said nothing"},
        "g": {"bystander": "I posted a note and watched it spiral"},
        "h": {"bystander": "The router died and I heard the stream cut out"},
        "i": {"bystander": "I sat through the whole thing and said nothing"}})
    check("titles: nine onlooker titles with different leads pass the set check",
          _spread["ok"] is True, str(_spread["repeated"]))
    check("titles: an onlooker title that never says what they saw has no frame",
          _title_closing_frame("The whole street was quiet that Sunday",
                               "bystander") is None)

    _t_owe = title_audit({**_t_good,
                          "villain": "I unplugged the router because game night mattered, "
                                     "and I owe $3,500."})
    check("titles: 'I owe' in the cost clause does not hide the admission at the front",
          _t_owe["villain"]["admission_first"] is True, str(_t_owe["villain"]))

    _t_open = title_audit({**_t_good,
                           "origin": "I got my cousin kicked out over a drying rack"})
    check("titles: a narrator title that opens on the ending is sent back",
          _t_open["origin"]["ok"] is False
          and any("opens on the punishment" in i for i in title_issues(_t_open)),
          str(_t_open["origin"]))
    _t_wrong = title_audit({**_t_good,
                            "origin": "The audit blamed me and I lost my shift"})
    check("titles: a title that only names the wrong side is sent back, for naming "
          "no ending rather than for style",
          _t_wrong["origin"]["ok"] is False
          and not _t_wrong["origin"]["outcome_hits"]
          and any("never says how it ended" in i for i in title_issues(_t_wrong)),
          str(_t_wrong["origin"]))
    for _cheap in ("never again will my sister skip a shift",
                   "the look on her face when I moved the meeting",
                   "turns out my sister kept skipping shifts",
                   "in the end my landlord stopped calling"):
        _cr = title_audit({**_t_good, "origin": _cheap})["origin"]
        check("titles: %r is not an ending" % _cheap, not _cr["outcome_hits"], str(_cr))
    _t_clear = title_audit({**_t_good,
                            "origin": "I lost my shift over a missing parcel, "
                                      "and the audit cleared me"})
    check("titles: the same authority word counts when it cleared the narrator",
          _t_clear["origin"]["outcome_hits"] != [] and _t_clear["origin"]["ok"] is True,
          str(_t_clear["origin"]))
    _t_hook = title_audit({**_t_good,
                           "origin": "You won't believe what my landlord did next"})
    check("titles: hook furniture is rejected",
          _t_hook["origin"]["ok"] is False, str(_t_hook["origin"]["hook_hits"]))
    _t_q = title_audit({**_t_good, "origin": "Why did my sister keep skipping shifts"})
    check("titles: a question is not a summary, punctuation or not",
          _t_q["origin"]["ok"] is False, str(_t_q["origin"]["hook_hits"]))
    _t_q2 = title_audit({**_t_good, "origin": "Why did my sister keep skipping shifts?"})
    check("titles: a question mark is caught too",
          _t_q2["origin"]["ok"] is False, str(_t_q2["origin"]["hook_hits"]))
    _t_label = title_audit({**_t_good,
                            "villain": "Villain's POV: I took credit and I regret it"})
    check("titles: the account may not be labelled",
          _t_label["villain"]["ok"] is False, str(_t_label["villain"]["label_hit"]))
    _t_long = title_audit({**_t_good, "bystander": "I heard about it in the hallway and "
                                              "said nothing at all for a whole year while "
                                              "everyone around me kept talking"})
    check("titles: over-length is rejected", _t_long["bystander"]["ok"] is False,
          str(_t_long["bystander"]["chars"]))
    _t_order = title_audit({**_t_good,
                            "villain": "I had to protect myself, so I let her carry it"})
    check("titles: the excuse may not come before the admission",
          _t_order["villain"]["admission_first"] is False,
          str(_t_order["villain"]))
    check("titles: an excuse-first title is told to lead with the admission",
          any("meets the defence first" in i for i in title_issues(_t_order)))
    _t_deny = title_audit({**_t_good,
                           "villain": "I took her shifts and I don't feel guilty"})
    check("titles: a title that denies the feeling is rejected",
          _t_deny["villain"]["ok"] is False, str(_t_deny["villain"]["denial_hits"]))
    _t_flat = title_audit({**_t_good, "villain": "I took the credit for her work"})
    check("titles: an excuse-free confession is flagged as flat",
          _t_flat["villain"]["ok"] is False
          and any("no trace of the excuse" in i for i in _t_flat["villain"]["issues"]),
          str(_t_flat["villain"]))
    _t_noob = title_audit({**_t_good, "bystander": "The rota was copied by someone else"})
    check("titles: the onlooker's title needs their own vantage point",
          _t_noob["bystander"]["ok"] is False, str(_t_noob["bystander"]))
    _t_drama = title_audit({**_t_good, "bystander": "I stood there horrified by what "
                                                  "she did to her own sister"})
    check("titles: outrage on someone else's behalf is rejected",
          _t_drama["bystander"]["ok"] is False, str(_t_drama["bystander"]["drama_hits"]))
    _t_dupe = title_audit({"origin": "I paid the rent for seven years",
                           "villain": "I paid the rent for seven years",
                           "bystander": "I heard it in the hallway and said nothing"})
    check("titles: two accounts may not share a title",
          _t_dupe["ok"] is False, str(title_issues(_t_dupe)))

    # --- the villain's title names the deed --------------------------------
    # Regression: _ADMIT_PATTERNS is a REMORSE vocabulary written for the villain's
    # prose, so five families on disk were scored as admitting nothing while their
    # villain named the act in the first four words. These are the real titles.
    _t_real = title_audit({
        "origin": "I got a huge water bill after my neighbor siphoned from the main line",
        "villain": "I siphoned water from the main line to keep my garden alive",
        "bystander": "I saw Victor attach a hose to main line while we were on fence"})
    check("titles: naming the act in the opening words IS the admission",
          _t_real["villain"]["act_open"] is True
          and _t_real["villain"]["admission"] is True, str(_t_real["villain"]))
    check("titles: a purpose clause counts as the hint of the excuse",
          _t_real["villain"]["excuse"] is True, str(_t_real["villain"]))
    check("titles: a real act-naming villain title with no cost is sent back for it",
          _t_real["villain"]["ok"] is False
          and all("what it cost them" in i for i in _t_real["villain"]["issues"]),
          str(_t_real["villain"]["issues"]))
    # Every one of these names the act, and none of them says what it cost them, so
    # all five are now sent back for the ending - the rule this account now shares
    # with the narrator's. The last two also carry no excuse.
    for _title, _missing in (
            ("I framed Jared for the mislabeling to protect my house.", "cost"),
            ("I overpaid the Riverside Rank by $12,000 because the rent was rising",
             "cost"),
            ("I siphoned water from the main line to keep my garden alive", "cost"),
            ("I fired Mara Chen on May 12, 2024.", "excuse and cost"),
            ("I entered the wrong account number", "excuse and cost")):
        _v = title_audit({**_t_good, "villain": _title})["villain"]
        check("titles: villain title opens on the act - \"%s\"" % _title[:34],
              _v["act_open"] is True, str(_v))
        check("titles: villain title \"%s\" is sent back for the missing %s"
              % (_title[:34], _missing),
              _v["ok"] is False
              and any("what it cost them" in i for i in _v["issues"])
              and (_missing != "excuse and cost"
                   or any("no trace of the excuse" in i for i in _v["issues"])),
              str(_v["issues"]))
    _v_three = title_audit({**_t_good,
                            "villain": "I took her shift because rent was due, and it "
                                       "cost me my job"})["villain"]
    check("titles: a villain title that closes on the cost passes",
          _v_three["ok"] is True, str(_v_three))
    _v_early = title_audit({**_t_good,
                            "villain": "I lost my job because I took the money"})["villain"]
    check("titles: a cost that lands before the excuse is sent back",
          _v_early["ok"] is False
          and any("cost them arrives before the excuse" in i
                  for i in _v_early["issues"]), str(_v_early["issues"]))
    # Teeth: a DEFENCE opens the same way structurally, so it must not be read as
    # naming the act. Every one of these was flagged before this change and stays
    # flagged after it.
    for _defence in ("I had to protect myself, so I let her carry it",
                     "I was upset about the whole thing",
                     "I needed the money more than she did",
                     "I didn't feel guilty about any of it",
                     "I tried to keep it quiet"):
        _v = title_audit({**_t_good, "villain": _defence})["villain"]
        check("titles: a defence is not an admission (\"%s\")" % _defence[:30],
              _v["act_open"] is False, str(_v))
    # Scoping proof: "because" excuses a title and must never reach the villain's
    # prose, whose bar this change is not allowed to move.
    # The flat phrase tables, which are the WORDING both buckets recognise. The
    # frames are deliberately not flattened in: a conjunction frame's individual cues
    # are not phrasings, and the power frame's second cue is a bare first-person
    # pronoun, which would match any sentence at all.
    _prose_only = tuple(p for _n, pats in _EXCUSE_REGISTER_RES for p in pats) + \
        tuple(re.compile(p, re.I) for p in _JUSTIFY_PATTERNS)
    _probe = "I did it because the rent was rising"
    check("titles: \"because\" excuses a title and is absent from the prose registers",
          any(p.search(_probe) for p in _TITLE_HINT_RES)
          and not any(p.search(_probe) for p in _prose_only))
    _t_words = title_prompts({"origin": "a", "villain": "b", "bystander": "c"}, None)[0]
    check("titles: the writer is told to name how it ended",
          "the vindication in plain words" in _t_words)
    check("titles: the villain title leads with the admission",
          "admission comes first and the excuse second" in _t_words)
    check("titles: and is told to close on what it cost them",
          "closes on what it cost them" in _t_words)
    check("titles: the onlooker title bans outrage",
          "not someone outraged on another person's behalf" in _t_words)
    check("titles: labels are banned from the title",
          "Never label the account" in _t_words)
    check("titles: the writer is told the prompt text is not to be reused",
          "never reuse or paraphrase any wording from these instructions" in _t_words)
    _t_body = title_prompts({"origin": "ORIGIN BODY"}, None)
    check("titles: an account with no POV asks only for the narrator's title",
          "Write the 1 title(s)" in _t_body[1] and "villain" not in _t_body[1])
    _t_stub = _StubGenerator("x")
    _t_stub_raw = _t_stub.chat(title_prompts(_t_good, None)[0], "user", tag="titles")
    _t_stub_titles = title_texts(extract_json(_t_stub_raw))
    check("titles: the stub's own title set passes the audit",
          len(_t_stub_titles) == 3 and title_audit(_t_stub_titles)["ok"],
          str(_t_stub_titles) + " " + str(title_issues(title_audit(_t_stub_titles))))
    _t_tt, _t_ta, _t_ti = title_pass(_t_stub, _t_good, None, verbose=False)
    check("titles: a clean set needs no repair call",
          len(_t_tt) == 3 and _t_ti["applied"] is False
          and _t_ti["violations_before"] == 0, str(_t_ti))
    check("titles: a bare string per account is accepted",
          title_texts({"origin": "I paid it", "villain": {"title": "I let her"},
                       "bystander": ""}) == {"origin": "I paid it", "villain": "I let her"})
    check("titles: quotes around a title are stripped",
          title_texts({"origin": "\u201cI paid the rent\u201d"})["origin"] == "I paid the rent")
    check("titles: a missing family folder yields no texts",
          load_family_texts("_no_such_folder_") == {})
    # --retitle is the one pass that writes over work already on disk, so it carries
    # the same guard the prose passes keep: a failed call, or a reply that came back
    # short, must leave a good titles.json exactly as it found it. Before this guard
    # the flag wrote unconditionally, so a 429 - or a truncated reply - replaced a
    # good file with {"titles": {}} and the family lost its titles for good.
    _rt_dir = Path(tmp) / "retitle"
    _rt_dir.mkdir(parents=True, exist_ok=True)
    (_rt_dir / "origin.md").write_text(
        "I paid the rent my sister kept skipping. Would you have said something?",
        encoding="utf-8")
    (_rt_dir / "villain_pov.md").write_text(
        "I let her cover my shifts. I know, but I had to.", encoding="utf-8")
    _rt_good = {"titles": {"origin": "I paid her rent for seven years and she paid me back",
                           "villain": "I let her cover my shifts - I know, but I had to"},
                "audit": {"ok": False}, "pass": {"applied": False}}
    _rt_path = _rt_dir / "titles.json"
    _rt_path.write_text(json.dumps(_rt_good, indent=2), encoding="utf-8")
    _rt_before = _rt_path.read_bytes()

    class _MuteTitlesStub(_StubGenerator):
        """The titles call returns nothing usable - a 429, or a truncated reply."""

        def chat(self, system, user, **kw):
            self.seen_tags.append(kw.get("tag", ""))
            return "(no json)"

    class _ShortTitlesStub(_StubGenerator):
        """A reply that titled only the narrator."""

        def chat(self, system, user, **kw):
            self.seen_tags.append(kw.get("tag", ""))
            return '{"origin": {"title": "I paid her rent for seven years and she paid me back"}}'

    _tt, _ta, _tinfo = retitle_family(_MuteTitlesStub("x"), _rt_dir, None, verbose=False)
    check("retitle: a call that returned nothing is refused, not written",
          _tinfo["wrote"] is False and not _tt, str(_tinfo))
    check("retitle: the good titles.json survives a failed call byte-identical",
          _rt_path.read_bytes() == _rt_before
          and json.loads(_rt_path.read_text(encoding="utf-8")) == _rt_good)
    _tt, _ta, _tinfo = retitle_family(_ShortTitlesStub("x"), _rt_dir, None, verbose=False)
    check("retitle: a reply that dropped the villain title is refused",
          _tinfo["wrote"] is False and "villain" in (_tinfo.get("reason") or ""),
          str(_tinfo))
    check("retitle: ...and both titles are still on disk",
          _rt_path.read_bytes() == _rt_before)
    # teeth: the guard, not luck, is what stopped those two writes - an empty set is
    # exactly what the pre-fix code handed straight to _write.
    check("retitle: teeth - the guard vetoes an empty set and allows a complete one",
          retitle_guard({"origin": "a"}, {}, {"reason": "title call failed: ValueError"})
          is not None
          and retitle_guard({"origin": "a"}, {"origin": "b", "villain": "c"}, {}) is None)
    _tt, _ta, _tinfo = retitle_family(_StubGenerator("x"), _rt_dir, None, verbose=False)
    check("retitle: a complete set does replace the file",
          _tinfo["wrote"] is True and len(_tt) == 3, str(_tinfo))

    _rt_fresh = Path(tmp) / "retitle-fresh"
    _rt_fresh.mkdir(parents=True, exist_ok=True)
    (_rt_fresh / "origin.md").write_text(
        "text. Would you have said something?", encoding="utf-8")
    _tt, _ta, _tinfo = retitle_family(_StubGenerator("x"), _rt_fresh, None, verbose=False)
    check("retitle: an untitled family is titled normally",
          _tinfo["wrote"] is True and (_rt_fresh / "titles.json").exists(), str(_tinfo))
    _rt_fresh_before = (_rt_fresh / "titles.json").read_bytes()
    _tt, _ta, _tinfo = retitle_family(_MuteTitlesStub("x"), _rt_fresh, None, verbose=False)
    check("retitle: a failed call on a fresh folder writes nothing",
          _tinfo["wrote"] is False
          and (_rt_fresh / "titles.json").read_bytes() == _rt_fresh_before, str(_tinfo))
    _tt, _ta, _tinfo = retitle_family(_StubGenerator("x"),
                                      Path(tmp) / "retitle-nothing", None, verbose=False)
    check("retitle: a folder with no stories reports it and writes nothing",
          _tinfo["wrote"] is False and not _tinfo.get("texts")
          and not (Path(tmp) / "retitle-nothing" / "titles.json").exists(),
          str(_tinfo))
    check("retitle: an unreadable titles.json protects nothing",
          read_title_file(Path(tmp) / "no-such-file.json") == {})


    # how the account lands: a question put to the viewer, and never a worn one
    _lq = closing_question_stats("The office went quiet. Would you have said something?")
    check("landing: a closing question is found", _lq["has_question"], str(_lq))
    check("landing: the question is kept clean",
          _lq["question"] == "Would you have said something?", repr(_lq["question"]))
    check("landing: a plain ending is not a question",
          not closing_question_stats("The office went quiet.")["has_question"])
    check("landing: a question inside closing quotes still counts",
          closing_question_stats("I never told her. So was I wrong?\u201d")["has_question"])
    _plain = "I paid it. She never knew. The office went quiet."
    _withq = "I paid it. She never knew. Would you have said something?"
    check("landing: a missing question is a narrator violation",
          any("question put to the viewer" in i
              for i in repair_brief(audit_text(_plain), "origin")))
    check("landing: a missing question is an onlooker violation",
          any("question put to the viewer" in i
              for i in repair_brief(audit_text(_plain), "bystander_pov")))
    check("landing: the villain is exempt from the question rule",
          not any("question put to the viewer" in i
                  for i in repair_brief(audit_text(_plain), "villain_pov")))
    check("landing: the question rule costs a point where it applies",
          question_penalty(audit_text(_plain)) == 1
          and question_penalty(audit_text(_withq)) == 0)
    _rep = stamp_questions(audit_text(_withq), ["Would you have said something?"])
    check("landing: a question already used is a repeat", _rep["closing_question_repeat"],
          str(_rep))
    check("landing: the worn question is named back",
          _rep["closing_question_repeat_of"] == "Would you have said something?")
    check("landing: a repeat costs a point on top of the missing one",
          question_penalty(_rep) == 1)
    check("landing: the brief names the worn question",
          any("already been used" in i for i in repair_brief(_rep, "origin")))
    check("landing: punctuation cannot hide a repeat",
          stamp_questions(audit_text("I paid it. She never knew. Was I wrong?"),
                          ["was i WRONG"])["closing_question_repeat"])
    check("landing: a fresh question is not a repeat",
          not stamp_questions(audit_text(_withq),
                              ["Am I the jerk?"])["closing_question_repeat"])

    # the mined ending is a measurement, and it is governed before it reaches a prompt
    _end_card = {"ending_style": "ends on a question to the viewer", "tone": "dry"}
    _eb = style_block(_end_card)
    check("style card: the mined ending is not printed verbatim",
          "ends on a question to the viewer" not in _eb, _eb)
    check("style card: the governed ending reaches the prompt",
          "close on ONE question put to the viewer" in _eb)
    check("style card: the villain is excluded from the question ending",
          "never asks the viewer anything" in _eb)
    check("style card: the ending rule reaches the narrator's prompt",
          "LAST LINE IS A QUESTION" in origin_prompts(ARCHETYPES["boss_humiliation"],
                                                       {"narrator": {"name": "Ada"}}, None)[0])
    check("style card: the question is forbidden in the villain's prompt",
          "NEVER ends on a question"
          in villain_pov_prompts({"narrator": {"name": "Ada"}}, "text", None)[0])
    _bab = bystander_pov_prompts({"narrator": {"name": "Ada"}}, "text", None, None)[0]
    check("style card: the question is required in the onlooker's prompt",
          "End on a QUESTION put to the friend" in _bab, _bab)
    # The gossip frame is the onlooker's alone. The narrator and the offender still
    # speak TO the viewer, so the block must not leak into their briefs.
    check("register: the onlooker gossips to a friend and only the onlooker does",
          "GOSSIP HEARD OVER SOMEBODY'S SHOULDER" in _bab
          and "GOSSIP HEARD OVER SOMEBODY'S SHOULDER"
          not in origin_prompts(ARCHETYPES["boss_humiliation"],
                                {"narrator": {"name": "Ada"}}, None)[0]
          and "GOSSIP HEARD OVER SOMEBODY'S SHOULDER"
          not in villain_pov_prompts({"narrator": {"name": "Ada"}}, "text", None)[0])

    # --- a shape may land on a STATEMENT instead of a question -----------------
    # Decided for rant_confession_revenge: its narrator never asks the viewer for a
    # verdict, because wanting the verdict is the one thing that character would never do.
    # The duty then runs the OTHER way - nothing asks for a question, and a question at
    # the end is the fault - so every place that used to demand one has to read the shape.
    _rant = ARCHETYPES["rant_confession_revenge"]
    _house = ARCHETYPES["boss_humiliation"]
    check("landing: the house rule is a question and a shape can override it",
          shape_ending_duty(None) == "question"
          and shape_ending_duty(_rant) == "statement"
          and shape_ending_duty(_house) == "question",
          str((shape_ending_duty(None), shape_ending_duty(_rant))))
    check("landing: a statement shape tags no account, every other shape still tags",
          not _question_tagged("origin", _rant)
          and not _question_tagged("bystander", _rant)
          and _question_tagged("origin", _house)
          and _question_tagged("origin"),
          str((_question_tagged("origin", _rant), _question_tagged("origin", _house))))
    _qcard = {"ending_style": "ends on a question to the viewer"}
    check("landing: the statement reaches the prompt and the question does not",
          "every account lands on a STATEMENT"
          in origin_prompts(_rant, {"narrator": {"name": "Ada"}}, _qcard)[0]
          and "close on ONE question put to the viewer"
          not in origin_prompts(_rant, {"narrator": {"name": "Ada"}}, _qcard)[0]
          and "close on ONE question put to the viewer"
          in origin_prompts(_house, {"narrator": {"name": "Ada"}}, _qcard)[0])
    check("landing: the narrator is told to land flat, and the house still asks",
          "THE LAST LINE IS A FLAT STATEMENT"
          in origin_prompts(_rant, {"narrator": {"name": "Ada"}}, None)[0]
          and "THE LAST LINE IS A QUESTION"
          in origin_prompts(_house, {"narrator": {"name": "Ada"}}, None)[0])
    check("landing: the onlooker's prompt lands the same way as the shape",
          "End on a STATEMENT"
          in bystander_pov_prompts({}, "text", None, None, arch=_rant)[0]
          and "End on a QUESTION put to the friend"
          in bystander_pov_prompts({}, "text", None, None)[0])
    _asked = audit_text("I paid it. She never knew the truth of it. Was I wrong?")
    check("landing: a question is a violation for a statement shape and not for the house",
          violation_count(_asked, "origin", _rant) == violation_count(_asked, "origin") + 1,
          str((violation_count(_asked, "origin"), violation_count(_asked, "origin", _rant))))
    _closed = audit_text("I paid it. She never knew the truth of it. That was the end.")
    check("landing: the brief asks for the opposite thing in each case",
          any("Rewrite the LAST line" in i for i in repair_brief(_asked, "origin", _rant))
          and any("does not end on a question" in i
                  for i in repair_brief(_closed, "origin"))
          and not any("end on a question" in i
                      for i in repair_brief(_closed, "origin", _rant)),
          str(repair_brief(_closed, "origin", _rant)))
    _drift_rant = card_drift("I paid it. She never knew the truth of it. Was I wrong?",
                             None, "origin", _rant)
    check("landing: the drift report knows which way a shape lands",
          _drift_rant["closing_question_required"] is False
          and any("lands on a statement" in f for f in _drift_rant["flags"]),
          str(_drift_rant["flags"]))
    _arc_flat = in_band.replace("?", ".")
    _why_house, _, _ = arc_verdict(_arc_flat, in_quotes, protected_tokens(early),
                                   len(early.split()))
    _why_rant, _, _ = arc_verdict(_arc_flat, in_quotes, protected_tokens(early),
                                  len(early.split()), None, _rant)
    check("landing: the arc pass refuses a lost question for the house shapes",
          _why_house == "the rewrite lost the closing question", _why_house)
    check("landing: and does not refuse a statement shape for keeping its statement",
          _why_rant != "the rewrite lost the closing question", _why_rant)
    check("villain: a shape can brief the offender's account in its own terms",
          "THE COLLAPSE IS HIS OPENING"
          in villain_pov_prompts({}, "draft", None, _rant)[0]
          and "THE COLLAPSE IS HIS OPENING"
          not in villain_pov_prompts({}, "draft", None)[0]
          and "SHAPE OVERRIDE" not in villain_pov_prompts({}, "draft", None, _house)[0],
          "the offender's account is briefed by the shape or it is not")

    # auto-load: the card cannot be skipped by forgetting a flag
    with tempfile.TemporaryDirectory() as _qd:
        _qp = Path(_qd) / "style_card.json"
        _qp.write_text(json.dumps({"tone": "dry, furious"}), encoding="utf-8")
        _auto, _src = resolve_style_card(None, False, _qp)
        check("style card: auto-loads when one sits beside the forge",
              bool(_auto) and _auto.get("tone") == "dry, furious" and _src == str(_qp),
              str(_src))
        check("style card: --no-style-card turns it off",
              resolve_style_card(None, True, _qp) == (None, ""))
        check("style card: an explicit path still wins",
              resolve_style_card(str(_qp), True, Path(_qd) / "missing.json")[0]["tone"]
              == "dry, furious")
        check("style card: an absent card is not an error",
              resolve_style_card(None, False, Path(_qd) / "missing.json") == (None, ""))

    # --- the bible replacing the cast the premise assigned ------------------
    # Measured on the real thing: 20260921-192938 was assigned the villain "a
    # former best friend" and its bible names "younger brother, favoured sibling" -
    # the culprit the archetype's shape suggests. It was re-forged into a different
    # story that read perfectly well, which is why this is caught at the bible.
    _assigned = dict(first, villain="a former best friend")
    check("bible cast: a replaced villain is found",
          bible_off_premise({"villain": {"relationship": "younger brother"}}
                            , _assigned)
          == [{"field": "villain", "assigned": "a former best friend",
               "wrote": "younger brother"}],
          str(bible_off_premise({"villain": {"relationship": "younger brother"}},
                                _assigned)))
    check("bible cast: the assigned villain is not flagged",
          bible_off_premise({"villain": {"relationship": "former best friend and "
                                                        "business partner"}},
                            _assigned) == [])
    check("bible cast: a hyphenated relationship still matches",
          bible_off_premise({"villain": {"relationship": "Mother-in-law"}},
                            dict(first, villain="a mother-in-law")) == [])
    check("bible cast: a richer relationship still matches",
          bible_off_premise({"villain": {"relationship": "ex-partner and next-door "
                                                        "neighbour"}},
                            dict(first, villain="an ex-partner")) == [])
    check("bible cast: a bible with no relationship is not judged",
          bible_off_premise({"villain": {"name": "Rex"}}, _assigned) == [])

    # --- the bible writing its own wrong instead of the assigned one ----------
    # Measured on the real thing: 20261120-024607 was assigned "finishes the last of
    # everything and never replaces it" and its bible staged a washing machine
    # nobody repaired. Both accounts were then faithful to a wrong nobody had
    # asked for and scored 0% on the opening they were built to carry.
    _wrong_prem = dict(first, injustice="finishes the last of everything and never "
                                             "replaces it")
    check("bible wrong: a substituted grievance is found",
          bool(bible_wrong_off_premise(
              {"the_injustice": "Rico kept dumping his laundry in the broken "
                                 "machine and the landlord refused to fix it."},
              _wrong_prem)))
    check("bible wrong: the assigned wrong in a story's own words is not flagged",
          bible_wrong_off_premise(
              {"the_injustice": "She finished the milk and the bread and never "
                                 "bought more, so there was nothing left each "
                                 "morning."}, _wrong_prem) == [],
          str(bible_wrong_off_premise(
              {"the_injustice": "She finished the milk and the bread and never "
                                 "bought more."}, _wrong_prem)))
    check("bible wrong: one shared mood word does not excuse a different wrong",
          bool(bible_wrong_off_premise(
              {"the_injustice": "Nobody in the family ever fixed the machine, and "
                                 "the flat stayed damp all winter."}, _wrong_prem)))
    check("bible wrong: a bible with no injustice is not judged",
          bible_wrong_off_premise({"villain": {"name": "Rex"}}, _wrong_prem) == [])
    check("bible wrong: a placeholder is not judged",
          bible_wrong_off_premise({"the_injustice": "x"}, _wrong_prem) == [])

    class _SwapsWrongOnce(_StubGenerator):
        """The bible that wrote the shape's own grievance, then obeys."""

        def __init__(self, origin_text):
            super().__init__(origin_text)
            self.bible_calls = 0

        def chat(self, system, user, **kw):
            if "story architect" in system:
                self.bible_calls += 1
                self.seen_tags.append(kw.get("tag", ""))
                wrong = ("the landlord let the washing machine stay broken for months"
                         if self.bible_calls == 1 else
                         "she finished the last of the milk and never bought more")
                return ('{"family_title": "T", "narrator": {"name": "Ada", '
                        '"job": "office worker"}, "villain": {"name": "Rex", '
                        '"relationship": "%s"}, "the_injustice": "%s", '
                        '"escalation_ladder": ["a", "b"], "vindication": "y", '
                        '"anchors": ["11 years"], '
                        '"backstory": {"narrator_before": "z"}}'
                        % (_wrong_prem["villain"], wrong))
            return super().chat(system, user, **kw)

    with tempfile.TemporaryDirectory() as _wrongtmp:
        _wrongdir = Path(_wrongtmp) / "wrong"
        _wrongstub = _SwapsWrongOnce("Eleven years. Then it hit me. " + "word " * 600)
        _wrongman = run_family(_wrongstub, "corporate_injustice", _wrongdir,
                               premise=_wrong_prem, verbose=False)
        check("bible wrong: the swap costs exactly one corrective call",
              _wrongstub.seen_tags.count("bible") == 1
              and _wrongstub.seen_tags.count("bible:wrong") == 1,
              str(_wrongstub.seen_tags))
        check("bible wrong: the bible kept stages the assigned wrong",
              "milk" in ((json.loads((_wrongdir / "bible.json").read_text(encoding="utf-8"))
                          .get("the_injustice")) or ""),
              str((_wrongdir / "bible.json").read_text(encoding="utf-8")[:200]))
        check("bible wrong: and the correction is recorded",
              (_wrongman.get("bible_wrong_check") or {}).get("corrected") is True
              and (_wrongman.get("bible_wrong_check") or {}).get("off_premise"),
              str(_wrongman.get("bible_wrong_check")))

    class _SwapsCastOnce(_StubGenerator):
        """The bible that wrote the shape's culprit, then obeys the correction."""

        def __init__(self, origin_text):
            super().__init__(origin_text)
            self.bible_calls = 0

        def chat(self, system, user, **kw):
            if "story architect" in system:
                self.bible_calls += 1
                self.seen_tags.append(kw.get("tag", ""))
                rel = ("a favoured younger brother" if self.bible_calls == 1
                       else "a former best friend")
                return ('{"family_title": "T", "narrator": {"name": "Ada", '
                        '"job": "office worker"}, "villain": {"name": "Rex", '
                        '"relationship": "%s"}, "the_injustice": "x", '
                        '"escalation_ladder": ["a", "b"], "vindication": "y", '
                        '"anchors": ["11 years"], '
                        '"backstory": {"narrator_before": "z"}}' % rel)
            return super().chat(system, user, **kw)

    with tempfile.TemporaryDirectory() as _casttmp:
        _castdir = Path(_casttmp) / "cast"
        _caststub = _SwapsCastOnce("Eleven years. Then it hit me. " + "word " * 600)
        _castman = run_family(_caststub, "corporate_injustice", _castdir,
                              premise=_assigned, verbose=False)
        check("bible cast: the swap costs exactly one corrective call",
              _caststub.seen_tags.count("bible") == 1
              and _caststub.seen_tags.count("bible:cast") == 1,
              str(_caststub.seen_tags))
        check("bible cast: the bible kept is the one with the assigned villain",
              ((json.loads((_castdir / "bible.json").read_text(encoding="utf-8"))
                .get("villain") or {}).get("relationship")) == "a former best friend",
              str((_castdir / "bible.json").read_text(encoding="utf-8")[:200]))
        check("bible cast: and the correction is recorded",
              (_castman.get("bible_cast_check") or {}).get("corrected") is True
              and (_castman.get("bible_cast_check") or {}).get("off_premise"),
              str(_castman.get("bible_cast_check")))

    class _AlwaysSwaps(_StubGenerator):
        """The bible that will not keep the cast, however it is asked."""

        def chat(self, system, user, **kw):
            if "story architect" in system:
                self.seen_tags.append(kw.get("tag", ""))
                return ('{"family_title": "T", "narrator": {"name": "Ada", '
                        '"job": "office worker"}, "villain": {"name": "Rex", '
                        '"relationship": "a favoured younger brother"}, '
                        '"the_injustice": "x", "escalation_ladder": ["a", "b"], '
                        '"vindication": "y", "anchors": ["11 years"], '
                        '"backstory": {"narrator_before": "z"}}')
            return super().chat(system, user, **kw)

    with tempfile.TemporaryDirectory() as _c2tmp:
        _c2dir = Path(_c2tmp) / "cast2"
        _c2stub = _AlwaysSwaps("Eleven years. Then it hit me. " + "word " * 600)
        _c2man = run_family(_c2stub, "corporate_injustice", _c2dir,
                            premise=_assigned, verbose=False)
        check("bible cast: a second swap is not paid for twice",
              _c2stub.seen_tags.count("bible:cast") == 1, str(_c2stub.seen_tags))
        check("bible cast: the swap is recorded even when it cannot be fixed",
              (_c2man.get("bible_cast_check") or {}).get("corrected") is False,
              str(_c2man.get("bible_cast_check")))
        check("bible cast: and the family is still finished",
              family_missing(_c2dir) == [], str(family_missing(_c2dir)))

    # --- resuming a family a dropped connection left half-forged --------------
    # The failure this exists for: a 120b family died at the villain stage on
    # APIConnectionError. Its texts were on disk, its MEASUREMENTS were not, and the
    # next run could only start a NEW family - so ~49,000 tokens bought half a family
    # that could never be finished. Each check below is one of those losses.
    def _refuses(fn) -> bool:
        try:
            fn()
        except SystemExit:
            return True
        except Exception:
            return False
        return False

    with tempfile.TemporaryDirectory() as _rtmp:
        _root = Path(_rtmp)

        class _DiesAtVillain(_StubGenerator):
            """The dropped connection, reproduced: the villain call never returns."""

            def chat(self, system, user, **kw):
                if kw.get("tag") == "villain-pov":
                    raise ConnectionError("simulated dropped connection")
                return super().chat(system, user, **kw)

        _died = _root / "died"
        try:
            run_family(_DiesAtVillain("Eleven years. Then it hit me. " + "word " * 600),
                       "corporate_injustice", _died, premise=first, verbose=False)
            check("resume: the simulated drop raised", False)
        except ConnectionError:
            check("resume: a drop mid-family leaves a folder, not a lost family", True)

        check("resume: the dropped run left its bible and its story on disk",
              (_died / "bible.json").exists() and (_died / "origin.md").exists())
        check("resume: the checkpoint records the premise it was built on",
              read_family_file(_died).get("premise", {}).get("archetype")
              == first["archetype"],
              str(read_family_file(_died).get("premise")))
        check("resume: and it names exactly what is still to buy",
              family_missing(_died) == ["villain", "titles", "critic"],
              str(family_missing(_died)))
        check("resume: the origin's measurements survived the drop",
              (read_family_file(_died).get("manifest") or {}).get(
                  "origin_audit", {}).get("stock_phrase_total", 0) >= 1,
              str((read_family_file(_died).get("manifest") or {}).get("origin_audit")))

        _kept_origin = (_died / "origin.md").read_bytes()
        _fin = _StubGenerator("clean text. no stock here.")
        _man = run_family(_fin, "corporate_injustice", _died, premise=first,
                          verbose=False, resume=True)
        check("resume: the kept stages cost no calls",
              "bible" not in _fin.seen_tags and "origin" not in _fin.seen_tags
              and "arc:locate" not in _fin.seen_tags,
              str(_fin.seen_tags))
        check("resume: only the missing stages were bought",
              [t for t in _fin.seen_tags if not str(t).endswith(":length")
               and not str(t).endswith(":continuity")]
              == ["villain-pov", "titles", "critique"],
              str(_fin.seen_tags))
        check("resume: the story a resume kept is not rewritten",
              (_died / "origin.md").read_bytes() == _kept_origin)
        check("resume: the family is complete again",
              family_missing(_died) == [], str(family_missing(_died)))
        check("resume: the resumed family is judged like any other",
              _man.get("publishable") is False
              and _man.get("publishable_blocked_by") == ["length_contract"],
              str(_man.get("publishable_blocked_by")))
        check("resume: the measurements from the first run came back",
              (_man.get("origin_audit") or {}).get("stock_phrase_total", 0) >= 1,
              str(_man.get("origin_audit")))

        # The loss that was measured LIVE, not imagined: a re-forge killed during
        # the origin's arc pass. origin.md had never been written, so the resume
        # re-bought the draft and every pass that had already run. Each check below
        # is one half of that loss.
        class _KilledAtArc(_StubGenerator):
            """The process killed mid-stage - what actually happened live.

            A ConnectionError would not reproduce it: arc_pass catches Exception
            from its locator on purpose (a locator that fails must not cost the
            story), so the run would carry on and this would test nothing. The real
            drop was external, so nothing inside the forge swallowed it - which is
            what KeyboardInterrupt stands in for.
            """

            def _maybe_die(self, kw):
                if str(kw.get("tag") or "").startswith("arc"):
                    raise KeyboardInterrupt("simulated kill")

            def chat(self, system, user, **kw):
                self._maybe_die(kw)
                return super().chat(system, user, **kw)

            def chat_json(self, system, user, **kw):
                # The arc's locator goes through chat_json, not chat.
                self._maybe_die(kw)
                return super().chat_json(system, user, **kw)

        _died2 = _root / "killed-arc"
        try:
            run_family(_KilledAtArc("Eleven years. Then it hit me. " + "word " * 600),
                       "corporate_injustice", _died2, premise=first, verbose=False)
            check("resume: a kill inside the origin stage raised", False)
        except KeyboardInterrupt:
            check("resume: a kill inside a stage still leaves its account on disk",
                  (_died2 / "origin.md").exists())
        _d2done = read_family_file(_died2).get("done") or []
        check("resume: and names the passes it reached", "origin:draft" in _d2done
              and "origin:repair" in _d2done and "origin" not in _d2done, str(_d2done))
        _again = _StubGenerator("clean text. no stock here.")
        run_family(_again, "corporate_injustice", _died2, premise=first,
                   verbose=False, resume=True)
        check("resume: a kill inside the origin stage does not re-buy the account",
              "origin" not in _again.seen_tags, str(_again.seen_tags))
        check("resume: it runs only the pass the kill interrupted",
              any(str(t).startswith("arc") for t in _again.seen_tags)
              and not any(t in ("origin:length", "origin:rhythm", "origin:repair")
                          for t in _again.seen_tags),
              str(_again.seen_tags))
        check("resume: the interrupted family finishes", family_missing(_died2) == [],
              str(family_missing(_died2)))

        class _DiesInVillain(_StubGenerator):
            """The same drop inside the villain's stage, after its draft was paid for."""

            def chat(self, system, user, **kw):
                if "villain's point of view" in system:
                    return ("I took the money and I never told anyone about it because "
                            "it was easier that way and nobody ever asked me a single "
                            "question about it. ") * 8
                # ANY villain_pov:* call, not one named pass. Pinning this to
                # "villain_pov:rhythm" made the test depend on the splitter NOT
                # finishing the draft on its own: when the splitter was fixed and no
                # rhythm call was bought, the simulated drop never fired and the
                # setup assertion failed instead of the thing under test.
                if str(kw.get("tag") or "").startswith("villain_pov:"):
                    raise ConnectionError("simulated dropped connection")
                return super().chat(system, user, **kw)

        _vd = _root / "died-villain"
        try:
            run_family(_DiesInVillain("Eleven years. Then it hit me. " + "word " * 600),
                       "corporate_injustice", _vd, premise=first, verbose=False)
            check("resume: the drop inside the villain stage raised", False)
        except ConnectionError:
            check("resume: a drop inside the villain stage leaves its account on disk",
                  (_vd / "villain_pov.md").exists())
        _vdone = read_family_file(_vd).get("done") or []
        check("resume: the villain's unfinished stage is recorded, not implied",
              "villain:draft" in _vdone and "villain" not in _vdone, str(_vdone))
        _vfin = _StubGenerator("clean text. no stock here.")
        run_family(_vfin, "corporate_injustice", _vd, premise=first,
                   verbose=False, resume=True)
        check("resume: a drop inside the villain stage does not re-buy it",
              "villain-pov" not in _vfin.seen_tags, str(_vfin.seen_tags))
        check("resume: and the villain's account still ends up finished",
              family_missing(_vd) == [], str(family_missing(_vd)))

        # A folder forged before any of this has no sub-stage record to consult, so
        # its accounts are taken exactly as they are - the old behaviour, kept.
        _legacy = _root / "legacy-no-record"
        _legacy.mkdir()
        (_legacy / "bible.json").write_text(json.dumps({
            "narrator": {"name": "Ada"}, "villain": {"name": "Rex"},
            "the_injustice": "x", "escalation_ladder": ["a"], "vindication": "y",
            "anchors": ["11 years"], "backstory": {"narrator_before": "z"},
        }), encoding="utf-8")
        (_legacy / "origin.md").write_text(
            "Eleven years. Then it hit me. " + "word " * 600, encoding="utf-8")
        _lg = _StubGenerator("clean text. no stock here.")
        run_family(_lg, "corporate_injustice", _legacy, premise=first,
                   verbose=False, resume=True)
        check("resume: a folder with no resume record keeps its accounts as they are",
              "origin" not in _lg.seen_tags, str(_lg.seen_tags))

        # Resuming an already-finished family must cost nothing and change nothing.
        _before = {p.name: p.read_bytes() for p in _died.iterdir() if p.is_file()}
        _third = _StubGenerator("clean text. no stock here.")
        run_family(_third, "corporate_injustice", _died, premise=first,
                   verbose=False, resume=True)
        _after = {p.name: p.read_bytes() for p in _died.iterdir() if p.is_file()}
        check("resume: a finished family buys no calls at all",
              _third.seen_tags == [], str(_third.seen_tags))
        # family.json is restamped on every checkpoint, so it is excluded; every
        # other file has to come back byte-identical.
        check("resume: a finished family's files are untouched",
              all(_after.get(k) == v for k, v in _before.items() if k != RESUME_FILE),
              str([k for k, v in _before.items()
                   if _after.get(k) != v and k != RESUME_FILE]))

        # picking a target: newest UNFINISHED, never a finished one
        _samples = _root / "samples"
        _old = _samples / "20260101-000000-boss_humiliation-an-old-lab"
        _new = _samples / "20260102-000000-boss_humiliation-a-new-lab"
        _story = "A sentence about work. " * 40
        for _d in (_old, _new):
            _d.mkdir(parents=True)
            (_d / "origin.md").write_text(_story, encoding="utf-8")
        (_new / "bible.json").write_text(
            json.dumps({k: ["x"] for k in REQUIRED_BIBLE_KEYS}), encoding="utf-8")
        for _f in ("villain_pov.md", "bystander_pov.md"):
            (_new / _f).write_text(_story, encoding="utf-8")
        (_new / "titles.json").write_text(
            json.dumps({"titles": {"origin": "A title"}}), encoding="utf-8")
        (_new / "critique.json").write_text(json.dumps({"overall": 8}), encoding="utf-8")
        check("resume: a complete family has nothing missing",
              family_missing(_new) == [], str(family_missing(_new)))
        check("resume: 'last' picks the newest UNFINISHED family, not the newest folder",
              find_resume_target(_samples, "last") == _old,
              str(find_resume_target(_samples, "last")))
        check("resume: an explicit folder is honoured",
              find_resume_target(_samples, str(_new)) == _new)
        check("resume: a --dry-run stub bible is NOT a finished stage",
              not stage_artefact_ok(_old, "bible"))
        _empty = _samples / "20260103-000000-boss_humiliation-empty"
        _empty.mkdir()
        check("resume: a folder holding neither bible nor story is refused",
              _refuses(lambda: find_resume_target(_samples, str(_empty))))

        # a folder forged before family.json existed: name + ledger, said out loud
        _legacy = _samples / "20260105-000000-boss_humiliation-a-town-hall"
        _legacy.mkdir()
        _lp, _lnotes = premise_for_folder(_legacy, {"used_premises": [],
                                                    "wheel_counts": {}})
        check("resume: a legacy folder recovers its shape and world from its name",
              _lp["archetype"] == "boss_humiliation" and _lp["world"] == "a town hall",
              str(_lp))
        check("resume: what could not be recovered is declared, not hidden",
              any("vindication" in n for n in _lnotes), str(_lnotes))
        check("resume: a recovered premise is complete enough to run",
              all(_lp.get(k) for k in ("narrator_role", "villain", "injustice",
                                       "stakes", "vindication")), str(_lp))
        _st_ledger = {"used_premises": [
            "boss_humiliation|a town hall|a shop steward|the landlord|"
            "blamed for a leak they reported|their only reference"],
            "wheel_counts": {}}
        _lp2, _lnotes2 = premise_for_folder(_legacy, _st_ledger)
        check("resume: the four wheels come back from the ledger when it has a match",
              _lp2["narrator_role"] == "a shop steward"
              and _lp2["stakes"] == "their only reference", str(_lp2))
        check("resume: the winding wheel is still declared as a stand-in",
              any("vindication" in n for n in _lnotes2), str(_lnotes2))
        check("resume: a folder whose name hides its shape is refused, not guessed at",
              _refuses(lambda: premise_for_folder(
                  _samples / "20260104-000000-mystery",
                  {"used_premises": [], "wheel_counts": {}})))

    # a resumed run re-enters record_run, and the counters decide what comes next
    _st_res = {"used_premises": [], "used_names": [], "archetype_counts": {},
               "wheel_counts": {}}
    record_run(_st_res, first, {}, {"created_at": "x", "out_dir": "z"})
    _once = (list(_st_res["used_premises"]), dict(_st_res["archetype_counts"]),
             {k: dict(v) for k, v in _st_res["wheel_counts"].items()})
    record_run(_st_res, first, {}, {"created_at": "x", "out_dir": "z"})
    _twice = (list(_st_res["used_premises"]), dict(_st_res["archetype_counts"]),
              {k: dict(v) for k, v in _st_res["wheel_counts"].items()})
    check("resume: recording the same premise twice does not double-count it",
          _twice == _once, f"{_once} vs {_twice}")
    # the ledger retires the questions already spent
    _st_q: dict = {"used_premises": [], "used_names": [], "archetype_counts": {}}
    record_run(_st_q, first, {}, {"created_at": "now", "out_dir": "x",
                                 "closing_questions": {
                                     "origin": "Would you have said something?",
                                     "bystander": ""}})
    check("state: records the closing questions",
          _st_q.get("used_closing_questions") == ["Would you have said something?"],
          str(_st_q.get("used_closing_questions")))
    record_run(_st_q, second, {}, {"created_at": "now", "out_dir": "y",
                                  "closing_questions": {
                                      "origin": "would you have said something"}})
    check("state: the same question is not retired twice",
          len(_st_q["used_closing_questions"]) == 1,
          str(_st_q["used_closing_questions"]))

    # the mined hook number governs questions, and it does not reopen the micro-hook cap
    _hcard = {"hook_density": "0.53 hook/question events per 100 words",
              "question_rate": "0.52 per 100 words (about one every 192 words)",
              "stock_hook_rate": "0.01 per 100 words",
              "keep": ["Short, punchy sentences"], "drop": ["Long, winding sentences"]}
    _hb = style_block(_hcard)
    check("hooks: the mined number is not printed bare",
          "hook/question events per 100 words" not in _hb, _hb)
    check("hooks: the line says what the number counts",
          "counts QUESTIONS to the listener" in _hb)
    check("hooks: the real question rate survives", "one every 192 words" in _hb)
    check("hooks: the micro-hook cap is restated", "TWO written hook lines" in _hb)
    check("hooks: questions are kept separate from the cap",
          "do not count against that cap" in _hb)
    check("hooks: the card's keep list reaches the prompt",
          "Keep doing: Short, punchy sentences" in _hb)
    check("hooks: the card's drop list reaches the prompt",
          "Do not do: Long, winding sentences" in _hb)
    check("hooks: no hook line when the card has no number",
          "counts QUESTIONS" not in style_block({"tone": "dry"}))
    check("hooks: no keep/drop line when the card has none",
          "Keep doing" not in style_block({"tone": "dry"}))
    check("hooks: both reach the narrator's prompt",
          "counts QUESTIONS to the listener" in
          origin_prompts(ARCHETYPES["boss_humiliation"],
                         {"narrator": {"name": "Ada"}}, _hcard)[0])
    check("hooks: a card with only the old field still renders (back-compat)",
          "counts QUESTIONS" in style_block({"hook_density": "0.53 events per 100 words"}))

    # a mined tense claim must not overwrite the house tense
    _pcard = {"pov": "First-person, present-tense narrative that drops the reader in."}
    _pb = style_block(_pcard)
    check("pov: a mined present-tense claim is stripped", "present" not in _pb.lower(), _pb)
    check("pov: the person and address survive", "First-person" in _pb, _pb)
    check("pov: a mined past-tense claim is stripped too (VOICE states the tense)",
          "past" not in style_block({"pov": "First-person, past-tense retelling"}).lower())
    check("pov: the card's own non-breaking hyphen is handled",
          "present" not in style_block(
              {"pov": "First\u2011person, present\u2011tense narrative that drops the "
                      "reader into the moment."}).lower())
    check("pov: a pov that is only a tense claim is dropped whole",
          "Point of view" not in style_block({"pov": "present tense"}))
    check("pov: no pov line when the card has none",
          "Point of view" not in style_block({"tone": "dry"}))
    check("pov: the mined pov still reaches the narrator's prompt",
          "Point of view: First-person" in
          origin_prompts(ARCHETYPES["boss_humiliation"], {"narrator": {"name": "Ada"}},
                         _pcard)[0])

    # the pipeline owns the bracketed label, so a title must never carry one
    _br_issues, _br_facts = _title_shape_issues(
        "[FULL STORY] My sister skipped her shifts", "origin")
    check("titles: a bracketed tag is a violation",
          any("bracketed tag" in i for i in _br_issues), str(_br_issues))
    check("titles: the tag is recorded on the facts",
          _br_facts.get("bracket_tag", "").startswith("[FULL STORY]"), str(_br_facts))
    check("titles: a clean title earns no bracket complaint",
          not any("bracketed tag" in i for i in
                  _title_shape_issues("My sister skipped her shifts", "origin")[0]))
    _tcard = {"title_pattern": "~70 characters, often opens with a short bracketed tag "
                               "before the title"}
    _tb = style_block(_tcard)
    check("style card: the mined bracketed-tag pattern is not passed through",
          "often opens with a short bracketed tag" not in _tb, _tb)
    check("style card: the title line says the pipeline adds the label",
          "added by the publishing pipeline" in _tb, _tb)
    check("style card: the measured title length survives", "~70 characters" in _tb, _tb)
    check("style card: no title line when the card has none",
          "Title pattern" not in style_block({"tone": "dry"}))

    # drift: does a finished draft sit where the card aimed it?
    _dcard = {"question_rate": "0.52 per 100 words (about one every 192 words)",
              "sentence_length": "median 8 words per sentence, most between 3 and 19",
              "length_seconds": 393}
    _dpast = ("I was 27 when the letter came. My landlord had taken the deposit. "
              "I photographed every page of the file. I sent the pictures to him twice. "
              "He did not answer me at all. I kept the receipts and I called. "
              "He paid every penny back in March. Was I wrong to take it that far?")
    _d = card_drift(_dpast, _dcard, "origin")
    check("drift: the card's question rate is parsed",
          _d["question_target_per_100"] == 0.52, str(_d["question_target_per_100"]))
    check("drift: the card's sentence median is parsed",
          _d["sentence_target"] == 8, str(_d["sentence_target"]))
    check("drift: a past-tense draft reads as past", _d["tense"] == "past", str(_d))
    check("drift: a closing question is found on the narrator's account",
          _d["closing_question_required"] and _d["closing_question"], str(_d))
    check("drift: a clean draft against its card carries no flags",
          not _d["flags"], str(_d["flags"]))
    check("drift: the villain is not held to the closing question",
          not card_drift(_dpast, _dcard, "villain")["closing_question_required"])
    check("drift: a missing closing question is flagged where it is required",
          any("closing question" in f for f in
              card_drift("I paid it. She never knew the truth about the money.",
                         _dcard, "origin")["flags"]))
    check("drift: present-tense phrasing is flagged",
          any("present-tense" in f for f in card_drift(
              "I am angry and I know he lies to me. She says the money is hers and I feel "
              "sick because I see the truth. I tell her nothing and she asks me again.",
              _dcard, "villain")["flags"]))
    check("drift: a question-heavy draft is flagged",
          any("heavy" in f for f in card_drift(
              "I was there. Why? Who knows? Was it me? Did she lie? Did he know? "
              + "I was quiet and I said nothing at all to anyone that day. " * 9,
              _dcard, "origin")["flags"]))
    check("drift: a sentence median outside the band is flagged",
          any("outside the" in f for f in card_drift(
              "I waited and waited and waited for the letter that never came to me in that "
              "whole autumn at all that year without a word from her. " * 3,
              _dcard, "origin")["flags"]))
    check("drift: no card still measures, with no targets",
          card_drift(_dpast, None, "origin")["question_target_per_100"] is None)
    check("drift: the report carries the four measures",
          len(drift_lines(_d)) == 4, str(drift_lines(_d)))

    # --- re-forging: a second draft of a premise that already exists ----------
    # The oldest families predate the rules (backstory, group voice, sentence band,
    # excuse mix, titles) and nothing can add those to prose already written. Their
    # premises survive exactly, so re-forging writes the same idea again under
    # today's rules into a NEW folder. What is checked here is that it costs
    # nothing to plan, that it cannot overwrite a family, and that it can be
    # stopped from being paid for twice.
    with tempfile.TemporaryDirectory() as _gtmp:
        _groot = Path(_gtmp)
        _gsrc = _groot / "20260101-000000-corporate_injustice-an-old-office"
        _gsrc.mkdir(parents=True)
        _gprem = {"archetype": "corporate_injustice", "world": "an old office",
                  "narrator_role": "a junior accountant",
                  "villain": "a department head",
                  "injustice": "credited for someone else's work",
                  "stakes": "the promotion they had earned",
                  "vindication": "the truth surfacing at the worst moment"}
        _gold = "Eleven years at that desk. " * 30
        (_gsrc / "origin.md").write_text(_gold, encoding="utf-8")
        save_family_file(_gsrc, {"schema": RESUME_SCHEMA, "premise": _gprem,
                                 "povs": ["villain", "bystander"],
                                 "titles": True, "done": ["bible", "origin"],
                                 "manifest": {"created_at": "2026-01-01T00:00:00+00:00"}})

        _gstate = load_state(_groot / "state.json")
        _jobs = plan_reforges([str(_gsrc)], _groot, _gstate, stamp="20260202-030405")
        check("reforge: planning produces one job", len(_jobs) == 1, str(len(_jobs)))
        _job = _jobs[0]
        check("reforge: the premise comes back from the family itself",
              _job["premise"] == _gprem, str(_job["premise"]))
        check("reforge: the new draft gets its own folder",
              _job["out"].name == "20260202-030405-corporate_injustice-an-old-office",
              _job["out"].name)
        check("reforge: the old folder is not the target",
              _job["out"] != _gsrc)
        check("reforge: it reports every stage the old draft was missing",
              _job["missing"] == ["bible", "villain", "bystander", "titles", "critic"],
              str(_job["missing"]))
        check("reforge: planning reads disk and writes nothing",
              sorted(p.name for p in _groot.iterdir()) == [_gsrc.name],
              str(sorted(p.name for p in _groot.iterdir())))

        # an outside folder, an unfinished family and plain junk are all refused
        _nope = plan_reforges([str(_groot / "nowhere")], _groot, _gstate)
        check("reforge: a folder that is not there is reported, not fatal",
              len(_nope) == 1 and bool(_nope[0].get("skip"))
              and _nope[0]["out"] is None, str(_nope))
        _gempty = _groot / "20260101-000000-infidelity_exposure-an-empty-one"
        _gempty.mkdir()
        (_gempty / "bible.json").write_text("{}", encoding="utf-8")
        _gok = _groot / "20260101-000005-neighbour_theft-a-corner-shop"
        _gok.mkdir()
        (_gok / "origin.md").write_text(_gold, encoding="utf-8")
        save_family_file(_gok, {
            "schema": RESUME_SCHEMA,
            "premise": dict(_gprem, archetype="neighbour_theft",
                            world="a corner shop"),
            "done": ["bible", "origin"], "manifest": {}})
        _mixed = plan_reforges([str(_gempty), str(_gok)], _groot, _gstate,
                               stamp="20260209-101112")
        check("reforge: a half-forged family points at --resume instead",
              bool(_mixed[0].get("skip")) and "--resume" in _mixed[0]["skip"],
              str(_mixed[0].get("skip")))
        check("reforge: one unusable source does not discard the good ones",
              len(_mixed) == 2 and not _mixed[1].get("skip")
              and _mixed[1]["out"] is not None,
              str([j.get("skip") for j in _mixed]))

        # forging the job writes a NEW family and leaves the old one alone
        _gstub = _StubGenerator("clean text. no stock here.")
        _gman = run_family(_gstub, _job["premise"]["archetype"], _job["out"],
                           premise=_job["premise"], style_card=None, verbose=False,
                           lineage=_job["source"])
        check("reforge: the new family is complete",
              family_missing(_job["out"]) == [], str(family_missing(_job["out"])))
        check("reforge: the new record names the family it came from",
              read_family_file(_job["out"]).get(REFORGE_FROM) == _gsrc.name,
              str(read_family_file(_job["out"]).get(REFORGE_FROM)))
        # the manifest run_family returns is the object the CLI writes out as
        # run_report.json, so this is the same claim checked one step earlier
        check("reforge: the report object carries the link too",
              _gman.get(REFORGE_FROM) == _gsrc.name, str(_gman.get(REFORGE_FROM)))
        check("reforge: and so does the manifest inside family.json",
              (read_family_file(_job["out"]).get("manifest") or {}
               ).get(REFORGE_FROM) == _gsrc.name)
        check("reforge: the old draft is untouched",
              (_gsrc / "origin.md").read_text(encoding="utf-8") == _gold
              and not (_gsrc / "villain_pov.md").exists())
        check("reforge: an ordinary family carries no such link",
              REFORGE_FROM not in read_family_file(_died))

        # and the same premise is not paid for twice by accident
        _again = plan_reforges([str(_gsrc)], _groot, _gstate, stamp="20260203-040506")
        check("reforge: a second run is skipped, not paid for",
              bool(_again[0].get("skip")) and _again[0]["out"] is None,
              str(_again[0].get("skip")))
        check("reforge: the skip names the family it already became",
              _job["out"].name in _again[0]["skip"], _again[0]["skip"])
        _forced = plan_reforges([str(_gsrc)], _groot, _gstate,
                                force=True, stamp="20260203-040506")
        check("reforge: --reforge-force plans it again",
              not _forced[0].get("skip") and _forced[0]["out"] is not None)

        # a premise the backfill invented is not a premise to spend a family on
        _gph = _groot / "20260101-000002-boss_humiliation-a-forgotten-place"
        _gph.mkdir()
        (_gph / "origin.md").write_text(_gold, encoding="utf-8")
        save_family_file(_gph, {
            "schema": RESUME_SCHEMA,
            "premise": {"archetype": "boss_humiliation", "world": "a forgotten place",
                        "narrator_role": "a 19-year-old saving for tuition",
                        "villain": "a business partner",
                        "injustice": "evicted on a technicality they were never told about",
                        "stakes": "the roof over their children's heads",
                        "vindication": "a cost that came back to the right person"},
            "done": ["bible"],
            "backfill_notes": [
                "no family.json in this folder - rebuilt from its name and the ledger",
                "narrator_role could not be recovered - used the least-used value "
                "('a 19-year-old saving for tuition'); it only reaches the critic's brief",
                "villain could not be recovered - used the least-used value "
                "('a business partner'); it only reaches the critic's brief"],
            "manifest": {}})
        check("reforge: the invented wheels are named",
              placeholder_wheels(_gph) == ["narrator_role", "villain"],
              str(placeholder_wheels(_gph)))
        _phjob = plan_reforges([str(_gph)], _groot, _gstate, stamp="20260206-070809")
        check("reforge: a placeholder premise is refused, not paid for",
              bool(_phjob[0].get("skip")) and _phjob[0]["out"] is None,
              str(_phjob[0].get("skip")))
        check("reforge: and the refusal names the wheels that were invented",
              "narrator_role" in _phjob[0]["skip"] and "villain" in _phjob[0]["skip"],
              _phjob[0]["skip"])
        _phforce = plan_reforges([str(_gph)], _groot, _gstate,
                                 force=True, stamp="20260206-070809")
        check("reforge: --reforge-force rebuilds it anyway",
              not _phforce[0].get("skip") and _phforce[0]["out"] is not None)
        check("reforge: and still says which wheels were invented",
              _phforce[0].get("placeholder") == ["narrator_role", "villain"],
              str(_phforce[0].get("placeholder")))

        # `vindication` is not part of the premise key and only reaches the
        # critic's brief, so a stand-in there warns but must not stop the run.
        _gvp = _groot / "20260101-000003-infidelity_exposure-a-quiet-office"
        _gvp.mkdir()
        (_gvp / "origin.md").write_text(_gold, encoding="utf-8")
        _gvprem = dict(_gprem, archetype="infidelity_exposure", world="a quiet office")
        save_family_file(_gvp, {
            "schema": RESUME_SCHEMA, "premise": _gvprem, "done": ["bible", "origin"],
            "backfill_notes": ["no family.json in this folder - rebuilt from its name "
                               "and the ledger",
                               "vindication could not be recovered - used the "
                               "least-used value ('a cost that came back to the "
                               "right person'); it only reaches the critic's brief"],
            "manifest": {}})
        _vjob = plan_reforges([str(_gvp)], _groot, _gstate, stamp="20260207-080910")[0]
        check("reforge: a stand-in vindication does not stop the run",
              not _vjob.get("skip") and _vjob["out"] is not None, str(_vjob.get("skip")))
        check("reforge: but it is still reported",
              _vjob.get("placeholder") == ["vindication"], str(_vjob.get("placeholder")))

        # a name that matches two ledger premises cannot say which is the real one
        _gtw = _groot / "20260101-000004-corporate_injustice-a-split-office"
        _gtw.mkdir()
        (_gtw / "origin.md").write_text(_gold, encoding="utf-8")
        save_family_file(_gtw, {
            "schema": RESUME_SCHEMA, "premise": dict(
                _gprem, world="a split office"), "done": ["bible", "origin"],
            "backfill_notes": ["no family.json in this folder - rebuilt from its name "
                               "and the ledger",
                               "role, villain, injustice and stakes recovered from "
                               "the ledger"],
            "manifest": {}})
        _twin_state = {"used_premises": [
            "corporate_injustice|a split office|a junior accountant|a department head|"
            "credited for someone else's work|the promotion they had earned",
            "corporate_injustice|a split office|a night porter|a shift manager|"
            "rota changed to freeze them out|their only income"]}
        check("reforge: two ledger premises at one shape and world are found",
              len(ambiguous_premise(_gtw, _twin_state)) == 2,
              str(ambiguous_premise(_gtw, _twin_state)))
        _twin_job = plan_reforges([str(_gtw)], _groot, _twin_state,
                                  stamp="20260208-091011")[0]
        check("reforge: an ambiguous premise is refused, not guessed",
              bool(_twin_job.get("skip")) and _twin_job["out"] is None,
              str(_twin_job.get("skip")))
        check("reforge: and the refusal says why the name is not enough",
              "share this folder's shape" in _twin_job["skip"], _twin_job["skip"])
        _twin_force = plan_reforges([str(_gtw)], _groot, _twin_state, force=True,
                                    stamp="20260208-091011")[0]
        check("reforge: --reforge-force builds it and still flags it",
              not _twin_force.get("skip") and _twin_force.get("ambiguous") == 2,
              str(_twin_force.get("ambiguous")))
        # an exact single match must NOT be flagged, and a family forged normally
        # answers from its own premise whatever the ledger holds
        check("reforge: a single ledger match is not ambiguous",
              ambiguous_premise(_gsrc, _twin_state) == [],
              str(ambiguous_premise(_gsrc, _twin_state)))
        save_family_file(_gtw, {"schema": RESUME_SCHEMA,
                                "premise": dict(_gprem, world="a split office"),
                                "done": ["bible", "origin"], "manifest": {}})
        check("reforge: a family with no backfill is never called ambiguous",
              ambiguous_premise(_gtw, _twin_state) == [])

        # two sources that share a shape AND a world must not collide
        _gsrc2 = _groot / "20260101-000001-corporate_injustice-an-old-office"
        _gsrc2.mkdir()
        (_gsrc2 / "origin.md").write_text(_gold, encoding="utf-8")
        save_family_file(_gsrc2, {"schema": RESUME_SCHEMA, "premise": _gprem,
                                  "done": ["bible", "origin"],
                                  "manifest": {}})
        _pair = plan_reforges([str(_gsrc), str(_gsrc2)], _groot, _gstate,
                              force=True, stamp="20260204-050607")
        check("reforge: two identical-looking premises get two folders",
              len({j["out"] for j in _pair}) == 2, str([j["out"].name for j in _pair]))
        check("reforge: and never the folder the first draft is already in",
              all(j["out"] != _gsrc and j["out"] != _gsrc2 for j in _pair))

        # A re-forge buys a whole family, so it has to survive the same drop a
        # normal family survives - including the link, which is what keeps the
        # premise from being paid for a third time afterwards.
        (_job["out"] / "critique.json").unlink()
        _gres = _StubGenerator("clean text. no stock here.")
        run_family(_gres, _job["premise"]["archetype"], _job["out"],
                   premise=_job["premise"], style_card=None, verbose=False,
                   resume=True)
        check("reforge: a resumed re-forge buys only what was missing",
              [t for t in _gres.seen_tags if not str(t).endswith(":continuity")]
              == ["critique"], str(_gres.seen_tags))
        check("reforge: and keeps the link back to the family it came from",
              read_family_file(_job["out"]).get(REFORGE_FROM) == _gsrc.name,
              str(read_family_file(_job["out"]).get(REFORGE_FROM)))
        _still = plan_reforges([str(_gsrc)], _groot, _gstate, stamp="20260205-060708")
        check("reforge: so the premise is still not paid for twice",
              bool(_still[0].get("skip")), str(_still[0]))


        # --- a shape decides how its own story ends, at all three layers -------
        # The petty shape's payoff is not "the flatmate quietly complies" - it is the
        # refusal, the mockery, and the tenancy ending it. That takes three seams, and
        # a shape that sets none of them builds the old prompts with no other symptom.
        _ple = ARCHETYPES["petty_domestic"]
        _pprem = {"archetype": "petty_domestic", "world": "a flat with one bathroom",
                  "narrator_role": "the only name on the lease",
                  "villain": "a cousin sleeping on the sofa bed",
                  "injustice": "leaves the toothpaste lid off",
                  "stakes": "one dry countertop",
                  "vindication": "the tenancy ends it, calmly"}

        def _bible_note_of(key):
            sysmsg, _ = bible_prompts(ARCHETYPES[key], dict(_pprem, archetype=key),
                                      None, None, [])
            return sysmsg

        _pbsys = _bible_note_of("petty_domestic")
        check("petty: the bible that invents the ladder is told this shape's ending",
              bool(_ple.get("bible_note")) and _ple["bible_note"][:40] in _pbsys)
        check("petty: and the bible override lands after the spine it overrides",
              _pbsys.find("SHAPE OVERRIDE") > _pbsys.find("POWERLESSNESS beat"))
        check("petty: no other shape is handed that note",
              all(_ple["bible_note"][:40] not in _bible_note_of(o)
                  for o in ("corporate_injustice", "boss_humiliation",
                            "bureaucratic_wall")))
        _bare = {k: v for k, v in ARCHETYPES["corporate_injustice"].items()
                 if k not in ("origin_note", "bible_note", "critic_stakes",
                              "title_note", "wheels")}
        _bare_sys, _ = bible_prompts(
            _bare, dict(_pprem, archetype="corporate_injustice"), None, None, [])
        check("bible: a shape with no note builds the prompt it always built",
              "SHAPE OVERRIDE" not in _bare_sys)

        _pt = {"origin": "I asked once and then I stopped asking"}
        _pts = title_prompts(_pt, None, arch=_ple)[0]
        check("petty: its narrator title is told to name the consequence",
              bool(_ple.get("title_note")) and _ple["title_note"][:40] in _pts)
        check("petty: and is NOT also handed a second, different title rule",
              "the vindication in plain words" not in _pts)
        _pts2 = title_prompts(_pt, None, arch=ARCHETYPES["corporate_injustice"])[0]
        check("titles: a shape with no note is told to name the ending too",
              "the vindication in plain words" in _pts2)
        check("titles: no note, no lane line",
              "whole appeal is the disproportion" not in _pts2)
        check("petty: the outcome word the user asked for passes the outcome check",
              title_audit({"origin": "My flatmate would not put the lid back so I "
                           "evicted him", "villain": "I left the lid off - I know, "
                           "but I was tired", "bystander": "I saw the notice on the "
                           "door and said nothing"})["origin"]["ok"] is True)

        # A folder carries its shape in its name, which is what --retitle reads.
        _pf = Path("20260901-010203-petty_domestic-a-flat-with-one-bathroom")
        check("petty: a folder with no record still reports its shape",
              arch_for_folder(_pf) is ARCHETYPES["petty_domestic"])
        check("petty: and an unknown folder reports none, rather than guessing",
              arch_for_folder(Path("20260901-010203-not_a_shape-at-all")) is None)

    # ---- rule 4.5.7: a family may not reuse its own wording ----------------
    _fam_o = ("The doors of his car open. My mother stood up and said nothing. "
              "I read the speech at his wedding and the room went quiet.")
    _fam_v = ("I called him Rust Bucket. The doors of his car open, and my mother "
              "stood up and said nothing. Then the room went quiet.")
    _fov = family_overlap({"origin": _fam_o, "villain_pov": _fam_v})
    check("family overlap: a borrowed six-word run is caught", not _fov["ok"],
          str(_fov["total"]))
    check("family overlap: the verdict names the run, not just its count",
          any("doors of his car open" in r for r in _fov["runs"]),
          str(_fov["runs"][:2]))
    check("family overlap: the longest shared passage is measured",
          _fov["longest"]["words"] >= 6, str(_fov["longest"]["words"]))
    _fact = "He owed $4,200 by 12 March 2021 to Ana Ruiz."
    check("family overlap: a shared FACT is not a shared sentence",
          family_overlap({"origin": _fact, "villain_pov": _fact})["ok"] is True)
    check("family overlap: one account has nothing to overlap with",
          family_overlap({"origin": _fam_o})["ok"] is True)

    class _OvStub:
        def __init__(self, reply):
            self.reply, self.n, self.seen = reply, 0, []

        def chat(self, system, user, **kw):
            self.n += 1
            self.seen.append(user)
            return self.reply

    _gos = _OvStub("(must never be asked for)")
    _clean_o = "I delivered parts for eleven years. Nobody asked my name."
    _clean_v = "I called him Rust Bucket at my mother's table and laughed."
    _t_c, _i_c = family_overlap_pass(
        _gos, {"origin": _clean_o, "villain_pov": _clean_v}, verbose=False)
    check("family overlap: a clean family costs no call", _gos.n == 0 and _i_c["ok"],
          str(_gos.n))

    _gos2 = _OvStub("I called him Rust Bucket at my mother's table and laughed.")
    _t_r, _i_r = family_overlap_pass(
        _gos2, {"origin": _fam_o, "villain_pov": _fam_v}, verbose=False)
    check("family overlap: a borrowed account is rewritten once", _gos2.n == 1,
          str(_gos2.n))
    check("family overlap: the rewrite is told which words were borrowed",
          any("doors of his car open" in u for u in _gos2.seen), "no run in the brief")
    check("family overlap: the rewrite is kept when it reduces the overlap",
          _i_r["after"] < _i_r["before"], "%s -> %s" % (_i_r["before"], _i_r["after"]))

    # ---- the length contract, measured rather than trusted ------------------
    _lc_ok = measure_length_contract({"origin": " ".join(["word"] * STORY_MIN_WORDS)},
                                     ["origin"])
    check("contract: an account inside the band passes", _lc_ok["ok"], str(_lc_ok))
    _lc_short = measure_length_contract({"origin": " ".join(["word"] * 500)}, ["origin"])
    check("contract: a short account is named with its exact deficit",
          not _lc_short["ok"] and _lc_short["missed"] == ["origin"]
          and _lc_short["accounts"]["origin"]["short_by"] == STORY_MIN_WORDS - 500,
          str(_lc_short["accounts"]))
    _lc_long = measure_length_contract({"origin": " ".join(["w"] * 900)}, ["origin"])
    check("contract: an over-long account is named too",
          not _lc_long["ok"] and _lc_long["accounts"]["origin"]["over_by"] == 900 - STORY_MAX_WORDS,
          str(_lc_long["accounts"]))

    print()
    if failures:
        print(f"❌ {len(failures)} check(s) failed: {failures}")
        return 1
    print("✅ all selftest checks passed")
    return 0


# ---------------------------------------------------------------------------
# re-forging: a second draft of a premise that already exists
# ---------------------------------------------------------------------------
# The oldest families on disk were forged before the rules they are now judged
# by - backstory grounding, the group witness, the sentence band, the excuse
# mix and the whole title stage all arrived afterwards, and prose already written
# cannot be re-measured into compliance. Their PREMISES are still good, though,
# and every family records its own exactly, so the way to keep those ideas is to
# write the story again under today's rules: a new folder, and the old draft left
# exactly where it is. Nothing here edits an existing family.

REFORGE_FROM = "reforged_from"


def reforged_into(out_root: Path, folder_name: str) -> Path | None:
    """The family a folder has already been re-forged into, if there is one.

    A re-forge costs a family's worth of tokens, which is far too much to spend
    on a repeated command. The link is recorded in the new family's own record,
    so this is a read of the folder tree rather than a second ledger that could
    drift out of sync with it.
    """
    if not out_root.is_dir():
        return None
    for rec in sorted(out_root.glob("*" + os.sep + RESUME_FILE)):
        try:
            data = json.loads(rec.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        if str(data.get(REFORGE_FROM) or "") == folder_name:
            return rec.parent
    return None


# The wheels a premise is identified by. `vindication` is deliberately absent:
# it is not part of premise_key, and a stand-in there only ever reaches the
# critic's brief, so it is a warning rather than a reason to stop.
REFORGE_KEY_WHEELS = ("archetype", "world", "narrator_role", "villain",
                      "injustice", "stakes")


def placeholder_wheels(out_dir: Path) -> list:
    """Wheels in this folder's recorded premise that were never recovered.

    The backfill could not invent what the ledger had never recorded, so it wrote
    a least-used value and said which field it was for. Those notes are the only
    place that fact survives - the premise itself looks like any other - so
    asking here is what stops a re-forge from spending a family's worth of tokens
    writing the wrong story well.
    """
    names = []
    for note in (read_family_file(out_dir).get("backfill_notes") or []):
        m = re.match(r"\s*(\w+) could not be recovered", str(note))
        if m:
            names.append(m.group(1))
    return names


def ambiguous_premise(out_dir: Path, state: dict) -> list:
    """Ledger premises this folder's NAME cannot tell apart.

    Only asked of a folder that discloses a backfill: a family forged normally
    answers from its own premise, whatever the ledger happens to hold. A folder
    whose name matches one ledger entry is exact; one that matches two was
    recovered by a coin toss, and that is worth knowing before spending a family.
    """
    record = read_family_file(out_dir)
    if not record.get("backfill_notes"):
        return []
    prem = record.get("premise") or {}
    if not prem.get("archetype"):
        return []
    want = slugify("%s %s" % (prem["archetype"], prem["world"]))
    hits = []
    for key in (state.get("used_premises") or []):
        parts = str(key).split("|")
        if len(parts) >= 2 and slugify("%s %s" % (parts[0], parts[1])) == want:
            hits.append(str(key))
    return hits if len(hits) > 1 else []


def reforge_source(spec: str, out_root: Path) -> Path:
    """Resolve --reforge to a family folder that actually holds a draft."""
    cand = Path(spec)
    if not cand.is_dir():
        under = out_root / spec
        cand = under if under.is_dir() else cand
    if not cand.is_dir():
        raise SystemExit(f"--reforge: no such folder: {cand}")
    cand = assert_safe_out_dir(cand)
    if not (cand / RESUME_FILE).exists() and not (cand / "bible.json").exists():
        raise SystemExit(
            f"--reforge: {cand} is not a family - it holds neither {RESUME_FILE} "
            "nor a bible")
    # A folder holding a bible but no story is half-forged, not unknown: the useful
    # answer is --resume, so the origin.md check below gets to give it. Matches
    # find_resume_target, which has always read a bible as evidence of a family.

    if not (cand / "origin.md").exists():
        raise SystemExit(
            f"--reforge: {cand} has no story in it yet (no origin.md), so there is "
            "no draft to write again - use --resume to finish it instead")
    return cand


def plan_reforges(specs, out_root: Path, state: dict,
                  force: bool = False, stamp: str | None = None) -> list:
    """Turn --reforge arguments into jobs. Spends nothing: it only reads disk.

    Each job carries the premise recovered from the old family, the fresh folder
    the new draft goes into, and a reason instead, when there is one to give -
    a folder that has already been re-forged is not paid for a second time
    unless --reforge-force says so.
    """
    stamp = stamp or datetime.now().strftime("%Y%m%d-%H%M%S")
    taken: set[str] = set()
    jobs: list = []
    for spec in specs:
        try:
            src = reforge_source(spec, out_root)
        except SystemExit as exc:
            # One bad argument must not cost the others in the same command, and
            # it must not be silent either: it becomes a skipped job carrying the
            # refusal's own words, so it shows up in the same report as the rest.
            jobs.append({"source": str(spec), "out": None, "premise": None,
                         "skip": str(exc), "bad_source": True})
            continue
        done = reforged_into(out_root, src.name)
        if done and not force:
            jobs.append({
                "source": src.name, "out": None, "premise": None,
                "skip": f"already re-forged as {done.name} - nothing spent "
                        "(pass --reforge-force to do it again)"})
            continue
        invented = placeholder_wheels(src)
        invented_core = [w for w in invented if w in REFORGE_KEY_WHEELS]
        if invented_core and not force:
            jobs.append({
                "source": src.name, "out": None, "premise": None,
                "skip": "the premise on disk is a placeholder - "
                        + ", ".join(invented_core)
                        + " could not be recovered when this folder was backfilled, "
                        "so a re-forge would write a DIFFERENT story well. Read "
                        "origin.md and set the premise yourself, or pass "
                        "--reforge-force to rebuild the placeholder as written"})
            continue
        twins = ambiguous_premise(src, state)
        if twins and not force:
            jobs.append({
                "source": src.name, "out": None, "premise": None,
                "skip": f"{len(twins)} ledger premises share this folder's shape and "
                        "world, and its name cannot say which one it was written "
                        "from - so the premise on disk may be the other one. Read "
                        "origin.md first, then --reforge-force to build the "
                        "placeholder as recorded"})
            continue
        premise, notes = premise_for_folder(src, state)
        base = f"{stamp}-{premise['archetype']}-{slugify(premise['world'])}"
        name, n = base, 2
        # Two shapes can share an archetype and a world (the ledger holds three
        # market-stall-row families), and the same second can be re-used by a
        # rerun - either way the new draft gets its own folder rather than
        # landing on top of a family that already exists.
        while name in taken or (out_root / name).exists():
            name = f"{base}-{n}"
            n += 1
        taken.add(name)
        job = {
            "source": src.name,
            "out": assert_safe_out_dir(out_root / name),
            "premise": premise,
            "notes": notes,
            "missing": family_missing(src),
        }
        if invented:
            # Reached only when --reforge-force was passed, or when the sole
            # stand-in is `vindication`. Either way it is said out loud.
            job["placeholder"] = invented
        if twins:
            job["ambiguous"] = len(twins)
        jobs.append(job)
    return jobs


# ---------------------------------------------------------------------------
# cli
# ---------------------------------------------------------------------------

def _list_archetypes() -> None:
    print("Story shapes that earned views on this channel:\n")
    for key, a in ARCHETYPES.items():
        print(f"  {key}")
        print(f"      {a['label']}")
        print(f"      shape: {a['frame']}")
        print(f"      evidence: {a['evidence']}\n")


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Manufacture emotional story families at volume (local tool; never touches the pipeline).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Archetypes: " + ", ".join(ARCHETYPES))
    ap.add_argument("--archetype", help="fix the story shape (default: pick the least-used)")
    ap.add_argument("--auto", action="store_true",
                    help="let the forge pick the least-used shape (without this, no --archetype just lists them)")
    ap.add_argument("--batch", type=int, default=1, help="how many families to generate")
    ap.add_argument("--plan", type=int, metavar="N",
                    help="print N unused premises and exit (spends nothing)")
    ap.add_argument("--count", action="store_true", help="how many distinct premises exist")
    ap.add_argument("--seed-number", type=int, help="seed the premise RNG (reproducible plans)")
    ap.add_argument("--seed", help="optional background/idea to steer the bible")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--state", default=str(DEFAULT_STATE), help="anti-repetition ledger")
    ap.add_argument("--style-card", help="style_card.json mined by vibe_miner.py")
    ap.add_argument("--no-style-card", action="store_true",
                    help="ignore the mined style_card.json sitting beside the forge "
                         "(auto-loaded otherwise)")
    ap.add_argument("--povs", default="villain",
                    help="the follow-up accounts written beside the narrator's "
                         "account; the default is the villain alone. Pass "
                         "'bystander' to add the room's account back.")
    ap.add_argument("--no-rhythm", action="store_true",
                    help="skip the post-generation sentence-rhythm pass")
    ap.add_argument("--no-arc", action="store_true",
                    help="skip the arc locate-and-repair stage (one small "
                         "call per family; it only buys a rewrite when the "
                         "measured peak is outside 60-85%%)")
    ap.add_argument("--law-in-writer", action="store_true",
                    help="EXPERIMENT: also brief the three writer prompts with "
                         "the measured sentence law, instead of only briefing "
                         "the repair passes (default: off)")
    ap.add_argument("--no-titles", action="store_true",
                    help="skip the title stage (one call per family; it is the "
                         "spoken first line, so leaving it on is the default)")
    ap.add_argument("--retitle", metavar="FOLDER", action="append",
                    help="write titles.json for an existing family folder "
                         "(one call each; pair with --dry-run to spend nothing)")
    ap.add_argument("--resume", nargs="?", const="last", metavar="FOLDER",
                    help="finish a family a dropped connection left half-forged: "
                         "every stage already on disk is kept and only the missing "
                         "calls are bought. Pass a folder name or path, or omit the "
                         "value for the newest unfinished family. One family a run.")

    ap.add_argument("--plan-repairs", action="store_true",
                    help="list every family whose stories fail the rules as they stand "
                         "now, and which passes each one needs. Reads what is on disk "
                         "only - no API call, nothing spent.")
    ap.add_argument("--repair-family", metavar="FOLDER", default=None,
                    help="re-run ONLY the passes a finished family fails under the "
                         "current rules, on the prose already on disk: the bible, the "
                         "premise, the draft and the ledger are all kept. A pass whose "
                         "rule already passes costs no call. --dry-run shows the plan "
                         "for free. One family a run.")
    ap.add_argument("--no-critic", action="store_true",
                    help="on --repair-family, keep the critic verdict already on disk "
                         "instead of re-scoring the repaired account. Saves one call; "
                         "the verdict then describes the prose before the repair.")
    ap.add_argument("--reforge", metavar="FOLDER", action="append",
                    help="write an existing family's premise AGAIN under the "
                         "current rules, into a new folder (repeatable). For the "
                         "families forged before the rules changed: the ideas are "
                         "kept, the old draft is left untouched, nothing is "
                         "overwritten. Pair with --dry-run to spend nothing.")
    ap.add_argument("--reforge-force", action="store_true",
                    help="re-forge even when this folder already has a re-forge; "
                         "without it the second run is skipped, not paid for")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--api-key")
    ap.add_argument("--min-interval", type=float, default=10.0,
                    help="floor between calls; real pacing is token-aware "
                         "(free tier: ~8,000 tokens/min)")
    ap.add_argument("--dry-run", action="store_true", help="write prompts, make no API calls")
    ap.add_argument("--list-archetypes", action="store_true")
    ap.add_argument("--selftest", action="store_true", help="offline checks; needs no key")
    args = ap.parse_args()

    if args.law_in_writer:
        global WRITER_SENTENCE_LAW
        WRITER_SENTENCE_LAW = True
        print('\u2699\ufe0f  --law-in-writer: the writer prompts are briefed with '
              'the measured sentence law as well as the repair passes')

    if args.selftest:
        return selftest()

    if args.count:
        print(f"{total_premises():,} distinct premises "
              f"= {len(ARCHETYPES)} shapes x {len(WORLD)} worlds x {len(NARRATOR_ROLE)} roles "
              f"x {len(VILLAIN)} villains x {len(INJUSTICE)} injustices x {len(STAKES)} stakes "
              f"x {len(VINDICATION)} vindications")
        print(f"That is {total_premises() / 90:.0f} months of 3-a-day videos before reuse.")
        return 0

    if args.plan_repairs:
        _root = Path(args.out)
        if not _root.is_dir():
            print("\u274c --plan-repairs: %s does not exist" % _root)
            return 2
        _rows = []
        for _d in sorted(_root.iterdir()):
            if not _d.is_dir() or _d.name.startswith("_"):
                continue
            if not (_d / "bible.json").exists() and not (_d / "origin.md").exists():
                continue
            _rows.append((_d, family_repair_plan(_d)))
        _needs = [(d, p) for d, p in _rows if p["needed"]]
        # Cheapest first: the point of the list is to spend the pool on the
        # families that need one pass, not to open with the expensive ones.
        _needs.sort(key=lambda row: (len(row[1]["checkpoints"]), row[0].name))
        print("\n\U0001f9e9 repair plan for %d famil%s"
              % (len(_rows), "y" if len(_rows) == 1 else "ies"))
        print("   %d fail the rules as they stand now, %d pass"
              % (len(_needs), len(_rows) - len(_needs)))
        if _needs:
            _counts: dict = {}
            for _d, _p in _needs:
                for _c in _p["checkpoints"]:
                    _counts[_c] = _counts.get(_c, 0) + 1
            print("   by pass: %s"
                  % ", ".join("%s x%d" % (k, v) for k, v in
                              sorted(_counts.items(), key=lambda kv: -kv[1])))
        for _d, _p in _needs:
            print("\n\U0001f527 %s" % _d.name)
            for _line in repair_plan_lines(_p):
                print("   " + _line)
            print("   at most %d call(s): a pass whose rule already passes costs none"
                  % (len(_p["checkpoints"]) + 1))
        if _needs:
            print("\nto repair one (one family a run, cheapest first):")
            for _d, _p in _needs:
                print("   python story_forge.py --repair-family %s" % _d.name)
        return 0

    state_path = Path(args.state)
    state = load_state(state_path)

    if args.plan:
        if not args.archetype:
            _list_archetypes()
        print(f"\n{args.plan} unused premises (nothing spent, ledger untouched):\n")
        for i, p in enumerate(plan_premises(args.plan, state, args.archetype, args.seed_number), 1):
            mark = "[used]" if premise_key(p) in set(state["used_premises"]) else "      "
            print(f"  {i:>3}. {mark} {summary_line(p)}")
        return 0

    if args.list_archetypes or (not args.archetype and not args.auto
                                and not args.retitle and not args.resume
                                and not args.reforge and not args.plan_repairs
                                and not args.repair_family):
        _list_archetypes()
        print("Add --archetype <key> to fix a shape, or --auto to let the forge pick the")
        print("least-used one itself. --plan N previews premises without spending anything.")
        return 0

    style_card, style_src = resolve_style_card(args.style_card, args.no_style_card)
    povs = tuple(p.strip() for p in args.povs.split(",") if p.strip())
    if not style_card:
        print("   (no style card — using the default voice. Mine one with vibe_miner.py)")

    if args.repair_family and args.dry_run:
        # The repair needs a key; the PLAN does not. A dry run here shows exactly
        # what would be re-run and spends nothing - and must not fall through to
        # the new-family dry run, which would write a prompt for a family nobody
        # asked for.
        _cand = Path(args.repair_family)
        if not _cand.is_dir():
            _under = Path(args.out) / args.repair_family
            _cand = _under if _under.is_dir() else _cand
        if not _cand.is_dir() or not (_cand / "origin.md").exists():
            print("\u274c --repair-family: no family folder at %s" % _cand)
            return 2
        _plan = family_repair_plan(_cand)
        print("\n\U0001fa79 repair plan (dry run): %s" % _cand.name)
        for _line in repair_plan_lines(_plan):
            print("   " + _line)
        if not _plan["needed"]:
            print("   \u2705 the prose on disk already passes the rules as they stand")
        print("   (dry run \u2014 nothing written, nothing spent)")
        return 0

    if args.dry_run:
        if args.retitle:
            # The flag's own help promises this spends nothing, so give it the one
            # thing a dry run is for: the exact brief, written out to be read.
            for folder in args.retitle:
                texts = load_family_texts(folder)
                if not texts:
                    print("\u274c no stories in %s (expected origin.md and the POV "
                          "files)" % folder)
                    continue
                sys_p, usr_p = title_prompts(
                    texts, style_card, folder_onlookers(folder),
                    arch=arch_for_folder(folder))
                path = Path(folder) / "prompt_titles.txt"
                _write(path, "%s\n\n%s\n" % (sys_p, usr_p))
                print("   wrote %s \u2014 no API call, nothing spent" % path)
            return 0
        if args.reforge:
            for job in plan_reforges(args.reforge, Path(args.out), state,
                                     force=args.reforge_force):
                if job.get("skip"):
                    print("   \u23ed\ufe0f  %s: %s" % (job["source"], job["skip"]))
                    continue
                print("   \U0001f501 %s -> %s" % (job["source"], job["out"].name))
                if job.get("placeholder"):
                    print("     \u26a0\ufe0f  not recovered when this folder was "
                          "backfilled: " + ", ".join(job["placeholder"]))
                if job.get("ambiguous"):
                    print("     \u26a0\ufe0f  %d ledger premises share this folder's "
                          "shape and world" % job["ambiguous"])
                run_family(_StubGenerator("(dry run)"), job["premise"]["archetype"],
                           job["out"], premise=job["premise"], povs=povs,
                           seed=args.seed, rhythm=not args.no_rhythm,
                           titles=not args.no_titles, arc=not args.no_arc,
                           style_card=style_card, ledger=state, dry_run=True,
                           lineage=job["source"])
                print("   wrote %s \u2014 no API call, nothing spent"
                      % (job["out"] / "prompt_bible.txt"))
            return 0
        rng = random.Random(args.seed_number)
        p = build_premise(args.archetype, state, rng)
        out = assert_safe_out_dir(Path(args.out) / f"dryrun-{slugify(datetime.now().strftime('%H%M%S'))}")
        gen = _StubGenerator("(dry run)")
        run_family(gen, p["archetype"], out, premise=p, povs=povs, seed=args.seed,
                   rhythm=not args.no_rhythm, titles=not args.no_titles,
                   arc=not args.no_arc,
                   style_card=style_card, ledger=state, dry_run=True)
        print(f"\nDry run complete — inspect {out / 'prompt_bible.txt'}. No API calls, nothing spent.")
        return 0

    key = resolve_api_key(args.api_key)
    if not key:
        print("❌ No Groq key. Put GROQ_API_KEY=... in .env (gitignored), export it, or pass "
              "--api-key. (Use --plan to work on premises without a key.)")
        return 2

    # Nothing above this line spends a call, so this is the last place a run can be
    # stopped for free: the forge refuses to start on a prototype that fails its own
    # offline checks. --selftest, --plan, --count, --plan-repairs and --dry-run all
    # return before here, so the checker cannot gate itself into a loop.
    import verify_prototype
    if not verify_prototype.health_gate("story_forge"):
        return 3

    gen = RateLimitedGroq(key, model=args.model, min_interval=args.min_interval)

    if args.retitle:
        for folder in args.retitle:
            titles, audit, info = retitle_family(gen, folder, style_card)
            if not info.get("texts"):
                print("\u274c %s" % info["reason"])
                continue
            print("\U0001f3f7\ufe0f  %s: %s" % (folder, ", ".join(info["texts"])))
            for key in _TITLE_ACCOUNTS:
                if key in titles:
                    ok = (audit.get(key) or {}).get("ok")
                    print("   %-10s %s \"%s\""
                          % (key + ":", "\u2713" if ok else "\U0001f6a9", titles[key]))
            if titles and not audit.get("ok"):
                print("   \U0001f6a9 problems: %s" % "; ".join(title_issues(audit)[:2]))
            if info["wrote"]:
                print("   wrote %s" % (Path(folder) / "titles.json"))
            elif (Path(folder) / "titles.json").exists():
                print("   \u21bb kept the titles already there (%s)" % info["reason"])
            else:
                print("   \u26a0\ufe0f  nothing written (%s)" % info["reason"])
        return 0

    rng = random.Random(args.seed_number)
    started = time.time()
    made, failed = 0, 0
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")

    # Planned here and forged by the loop below, so a re-forge gets the same
    # ledger bookkeeping, the same run report and the same summary as any other
    # family instead of a second copy of that code drifting away from this one.
    reforge_jobs = plan_reforges(args.reforge or [], Path(args.out), state,
                                 force=args.reforge_force)
    for job in reforge_jobs:
        if job.get("skip"):
            print(f"  \u23ed\ufe0f  {job['source']}: {job['skip']}")
        else:
            print(f"  \U0001f501 {job['source']} -> {job['out'].name}")
            print(f"     premise: {summary_line(job['premise'])}")
            if job.get("placeholder"):
                print("     \u26a0\ufe0f  not recovered when this folder was backfilled: "
                      + ", ".join(job["placeholder"]))
            if job.get("ambiguous"):
                print("     \u26a0\ufe0f  %d ledger premises share this folder's shape "
                      "and world, so the premise below may not be the one it was "
                      "written from" % job["ambiguous"])
            if job.get("missing"):
                print("     note: the old draft is missing "
                      f"{', '.join(job['missing'])}; the new one is written whole")

    if args.resume and args.repair_family:
        print("\u274c --resume and --repair-family do different things: --resume "
              "finishes a half-forged family, --repair-family re-runs the passes "
              "a finished one fails. Pick one.")
        return 2
    resume_out, resume_premise, resume_record = None, None, {}
    if args.resume:
        resume_out = find_resume_target(Path(args.out), args.resume)
        resume_record = read_family_file(resume_out)
        resume_premise, _rnotes = premise_for_folder(resume_out, state)
        for _n in _rnotes:
            print(f"  premise: {_n}")
        print(f"  premise: {summary_line(resume_premise)}")
        _kept = [s for s in family_stages_expected(resume_record)
                 if stage_artefact_ok(resume_out, s, resume_record)]
        print(f"  already on disk: {', '.join(_kept) or 'nothing'}")
        print(f"  buying calls for: "
              f"{', '.join(family_missing(resume_out, resume_record)) or 'nothing'}")

    titles_flag = not args.no_titles
    povs_flag = povs
    if args.repair_family:
        _cand = Path(args.repair_family)
        if not _cand.is_dir():
            _under = Path(args.out) / args.repair_family
            _cand = _under if _under.is_dir() else _cand
        if not _cand.is_dir() or not (_cand / "origin.md").exists():
            print("\u274c --repair-family: no family folder at %s" % _cand)
            return 2
        repair_out = assert_safe_out_dir(_cand)
        _record = read_family_file(repair_out)
        _plan = family_repair_plan(repair_out)
        print("\n\U0001fa79 repair plan: %s" % repair_out.name)
        for _line in repair_plan_lines(_plan):
            print("   " + _line)
        if not _plan["needed"]:
            print("   \u2705 the prose on disk already passes the rules as they stand "
                  "- nothing to re-run, nothing spent")
            return 0
        if args.dry_run:
            print("   (dry run \u2014 nothing written, nothing spent)")
            return 0
        _dropped = invalidate_family_for_repair(repair_out, _plan,
                                                refresh_critic=not args.no_critic)
        print("   re-entering only: %s" % ", ".join(_dropped))
        print("   kept: %s" % ", ".join(read_family_file(repair_out).get("done") or []))
        # What the family was asked for, not what this command line defaults to:
        # a family forged without titles or without a POV must not grow one now.
        povs_flag = tuple(_record.get("povs") or povs)
        titles_flag = bool(_record.get("titles", True))
        resume_out = repair_out
        resume_premise, _rp_notes = premise_for_folder(repair_out, state)
        for _n in _rp_notes:
            print("   premise: %s" % _n)
        resume_record = read_family_file(repair_out)

    total = len(reforge_jobs) if reforge_jobs else args.batch
    for i in range(1, total + 1):
        lineage = None
        if reforge_jobs:
            job = reforge_jobs[i - 1]
            if job.get("skip"):
                continue
            premise, out, lineage = job["premise"], job["out"], job["source"]
        elif resume_out is not None:
            if i > 1:
                break
            premise, out = resume_premise, resume_out
        else:
            try:
                premise = build_premise(args.archetype, state, rng)
            except RuntimeError as exc:
                print(f"\u274c {exc}")
                break
            folder = f"{stamp}-{premise['archetype']}-{slugify(premise['world'])}"
            out = assert_safe_out_dir(Path(args.out) / folder)
        print(f"\n\U0001f525 Family {i}/{total}"
              f"{' (resumed)' if resume_out is not None else ''}"
              f"{' (re-forged)' if lineage else ''}")
        if lineage:
            print(f"   re-forging the premise from {lineage}")
        try:
            manifest = run_family(gen, premise["archetype"], out, premise=premise, povs=povs_flag,
                                  seed=args.seed, style_card=style_card, ledger=state,
                                  rhythm=not args.no_rhythm,
                                  titles=titles_flag,
                                  arc=not args.no_arc,
                                  resume=resume_out is not None,
                                  refresh_critic=(bool(args.repair_family)
                                                  and not args.no_critic),
                                  lineage=lineage)
        except Exception as exc:
            failed += 1
            print(f"   ❌ failed: {type(exc).__name__}: {exc}")
            print(f"   (nothing was published; partial output may be in {out})")
            continue

        record_run(state, premise, manifest.get("bible", {}), manifest)
        manifest["generation"] = {
            "calls": gen.calls, "retries": gen.retries,
            "seconds_waited": round(gen.seconds_waited, 1),
            "seconds_total": round(time.time() - started, 1),
            # The daily ceiling is stated in tokens, so the cost of a family has
            # to be recorded rather than inferred from a cap message.
            "tokens_used": gen.tokens_used,
        }
        manifest.pop("bible", None)  # already on disk as bible.json
        _write(out / "run_report.json", json.dumps(manifest, indent=2, ensure_ascii=False))
        save_state(state_path, state)

        audit = manifest.get("origin_audit", {})
        made += 1
        print(f"   ✅ {out}")
        rh = (manifest.get("rhythm") or {}).get("origin") or {}
        rh_note = ""
        if rh.get("applied"):
            rh_note = (f" | rhythm {rh['before']['median']} -> {rh['after']['median']} median, "
                       f"long {rh['before']['pct_over_hard']}% -> {rh['after']['pct_over_hard']}%")
        elif rh.get("reason"):
            rh_note = f" | rhythm not applied: {rh['reason']}"
        print(f"      origin: {audit.get('words', '?')} words, "
              f"{audit.get('stock_phrase_total', '?')} stock phrase(s), "
              f"avg {audit.get('avg_words_per_sentence', '?')} words/sentence, "
              f"score {manifest.get('overall', '?')}{rh_note}")
        _drift = (manifest.get("drift") or {}).get("origin") or {}
        if _drift:
            print("      drift: %s" % " | ".join(drift_lines(_drift)))
            if _drift.get("flags"):
                print("      \U0001f6a9 drift flags: %s" % "; ".join(_drift["flags"]))
        if manifest.get("publishable") is False:
            print("      🚩 the critic says NOT publishable — read critique.json before using it")
        _arc = manifest.get("arc") or {}
        if _arc.get("verified") and _arc.get("climax_in_band") is False:
            print("      \U0001f6a9 arc: climax lands at %.0f%% (target %d-%d%%) - %s"
                  % (_arc["positions"]["climax"], ARC_CLIMAX_MIN_PCT, ARC_CLIMAX_MAX_PCT,
                     "; ".join(_arc.get("notes") or [])))
        elif _arc.get("verified") is False:
            print("      \u26a0\ufe0f  arc unverified: %s"
                  % "; ".join(_arc.get("notes") or []))
        _rep = (manifest.get("repair") or {}).get("origin") or {}
        if _rep.get("applied"):
            print("      \U0001f9f9 repair cut origin violations %d -> %d"
                  % (_rep["violations_before"], _rep["violations_after"]))
        elif _rep.get("reason"):
            print("      \u00b7 origin repair not applied: %s" % _rep["reason"])

    print(f"\n{'=' * 60}")
    print(f"Forged {made}/{total} families in {round(time.time() - started)}s "
          f"({gen.calls} calls, {gen.retries} retries, {failed} failed)")
    print(f"Ledger: {len(state['used_premises'])} premises and {len(state['used_names'])} "
          f"names now reserved as used -> {state_path.name}")
    print(f"Remaining unused premises: ~{total_premises() - len(state['used_premises']):,}")
    print(f"\nRead origin.md in each folder — those are the ones that would become videos. "
          f"The pipeline does not read this folder; moving a story into production is a "
          f"deliberate, separate step.")
    return 1 if failed and not made else 0


if __name__ == "__main__":
    sys.exit(main())
