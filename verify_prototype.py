#!/usr/bin/env python
"""Is the prototype still healthy? One command, one verdict.

    python verify_prototype.py              run every check
    python verify_prototype.py --record     accept today's corpus numbers as the baseline
    python verify_prototype.py --verbose    print each stage's raw output
    python verify_prototype.py --gate       quiet: the exit status is the verdict
    python verify_prototype.py --gateselftest   prove the gate refuses a red tree

Every entry point that can spend the API key calls health_gate() before its first
call, so a run is refused outright when these checks fail. FORGE_SKIP_HEALTHCHECK=1
bypasses that once, loudly, for the case where the checker itself is what you are
fixing.

Everything here is offline and read-only: no API key, no model call, no file written
except verify_baseline.json when --record is passed. The checks are the ones the
prototype already ships, driven through their own entry points rather than re-tested
here, so this file cannot quietly disagree with the tools it is checking:

  1. modules import                story_forge, config and the two repair tools load
  2. forge selftest                story_forge.py --selftest
  3. repair selfcheck              forge_continuity_repair.py --selfcheck
  4. fixture selfcheck             forge_live_fixture.py --selfcheck
  5. padding selfcheck             forge_villain_padding.py --selfcheck (the filler
                                   cleaner: it deletes sentences, so its guards are
                                   the thing most worth re-proving)
  6. selfref selfcheck             forge_villain_selfref.py --selfcheck (the pass
                                   that re-attributes the account's own sentences)
  7. nothing was written           every file under forge_samples/ hashes the same
                                   before and after stages 1-6
  8. the count is repeatable       --ownership --all and --claims --all, run twice,
                                   give identical totals
  9. gate is wired                 every spending entry point still calls
                                   health_gate() and returns 3 when it says no,
                                   before it builds the model client (read from
                                   the syntax tree, not from the text)

--gateselftest is the dynamic half of stage 9: it copies the tree twice, breaks one
stage in one copy and replaces the checker with a red stub in the other, then proves
the gate refuses and that the model client is never constructed. It costs a full
suite twice, so it is not run on every check - it runs when it needs to (stage 10).

 10. gate self-test is current       the self-test has passed against the code as it
                                   is on disk right now

Stage 10 is what makes the self-test un-forgettable. A stamp (verify_gate_stamp.json)
records a fingerprint of this file and of every spending entry point the last time the
self-test passed. If any of those has changed - a guard moved, a stage rewritten,
health_gate() edited - the ONLY thing that differs is the stamp, so the next run of
this checker (which is every paid run, through health_gate) runs the full self-test
by itself and goes red if it fails. Nobody has to remember: the gate cannot pass on
code its self-test has not seen. It costs about four minutes, once per change, and
then the stamp matches again and nothing reruns.

The fingerprint is taken over the gate's code, not over the whole file: this file
with its docstrings stripped, and for each entry point the guard, its refusal, the
calls that can build the model client, and their order against the guard. A comment
fixed two thousand lines away from the gate costs nothing; a rewritten guard cannot
keep a stamp.

Then the two corpus counts are printed and compared with the recorded baseline, so a
family that quietly gained a copied sentence shows up as a move rather than as drift
nobody notices. A move is reported, not hidden, and does not fail the run by itself -
families are added and repaired on purpose; a check failing does.
"""

import argparse
import ast
import contextlib
import datetime
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.abspath(__file__))
GATE_ENV = "FORGE_SKIP_HEALTHCHECK"
BASELINE = os.path.join(ROOT, "verify_baseline.json")
STAMP = os.path.join(ROOT, "verify_gate_stamp.json")
SELFTEST_ENV = "FORGE_GATE_SELFTEST_NESTED"
SAMPLES = os.path.join(ROOT, "forge_samples")
PLANTED = "_live_broken_fixture"     # broken on purpose, by forge_live_fixture.py
PY = sys.executable or "python"

STAGE_TIMEOUT = 900


def run(args, timeout=STAGE_TIMEOUT, cwd=None, env=None):
    """Run a check and hand back (status, text). Never raises on a failed check."""
    try:
        proc = subprocess.run([PY] + args, cwd=cwd or ROOT, timeout=timeout, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except subprocess.TimeoutExpired:
        return 124, "timed out after %ds" % timeout
    out = proc.stdout.decode("utf-8", "replace")
    return proc.returncode, out.replace("\r\n", "\n")


def exc_line(text):
    """The line that says why something broke, not whatever was printed last."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    for line in reversed(lines):
        if re.search(r"\w*(Error|Exception)\b", line):
            return line[:160]
    return (lines[-1][:160] if lines else "no output")


def families(n):
    return "%d famil%s" % (n, "y" if n == 1 else "ies")


def count_checks(text):
    """('PASS', 'FAIL') line prefixes, which every tool here prints."""
    ok = sum(1 for l in text.splitlines() if l.lstrip().startswith("PASS"))
    bad = sum(1 for l in text.splitlines() if l.lstrip().startswith("FAIL"))
    return ok, bad


def tree_hash():
    """One hash over every file under forge_samples/, so a stray write is visible."""
    h = hashlib.sha256()
    if not os.path.isdir(SAMPLES):
        return "no forge_samples/"
    files = []
    for base, dirs, names in os.walk(SAMPLES):
        dirs.sort()
        for name in sorted(names):
            files.append(os.path.join(base, name))
    for path in sorted(files):
        h.update(os.path.relpath(path, ROOT).replace("\\", "/").encode())
        try:
            with open(path, "rb") as fh:
                h.update(hashlib.sha256(fh.read()).digest())
        except OSError as exc:
            h.update(str(exc).encode())
    return "%s (%d files)" % (h.hexdigest()[:16], len(files))


def parse_count(text, kind):
    """The summary block of --ownership/--claims, as numbers rather than prose."""
    got = {}
    if kind == "thefts":
        m = re.search(r"(\d+) narrator-only sentence\(s\) held word for word", text)
        if m:
            got["total"] = int(m.group(1))
    else:
        m = re.search(r"(\d+) narrator claim\(s\) still asserted", text)
        if m:
            got["total"] = int(m.group(1))
        m = re.search(r"(\d+) pair\(s\) read as one loss", text)
        got["possible"] = int(m.group(1)) if m else 0
    m = re.search(r"(\d+) of (\d+) famil\w* read zero", text)
    if m:
        got["clean"], got["seen"] = int(m.group(1)), int(m.group(2))
    m = re.search(r"(\d+) shared closing question", text)
    got["closers"] = int(m.group(1)) if m else 0

    # Which families are dirty, by name, so a move can be read and not just counted.
    dirty = []
    for line in text.splitlines():
        m = re.match(r"^(.{1,58}?)\s{2,}(\d+)\s+\w+ \d+", line)
        if m and int(m.group(2)) > 0:
            dirty.append(m.group(1).strip())
    got["dirty"] = dirty
    return got


def health_gate(tool):
    """Refuse to let `tool` spend a call until the offline checks pass.

    The gate runs this file in --gate mode rather than repeating the checks, so it
    cannot disagree with `python verify_prototype.py` about whether the prototype is
    healthy. Returns True when the caller may proceed.
    """
    # ASCII only: this runs under whatever stdout the calling tool has, and a Windows
    # console can be cp1252, where an arrow or a tick is a UnicodeEncodeError in the
    # middle of the check that was supposed to protect the run.
    if os.environ.get(GATE_ENV):
        print("\n  NOTE: health check SKIPPED - %s is set. %s runs its checks "
              "unverified." % (GATE_ENV, tool))
        return True
    print("\n  health check before %s is allowed to spend anything (about 30s, "
          "offline, needs no key)" % tool)
    started = time.time()
    status, text = run([os.path.join(ROOT, "verify_prototype.py"), "--gate"])
    print(text.rstrip())
    if status == 0:
        print("  PASSED in %.0fs - %s may run" % (time.time() - started, tool))
        return True
    print()
    print("  REFUSED - %s will not start." % tool)
    print("     Its own offline checks failed above. Spending the day's key on a")
    print("     prototype that fails its own checks is worse than not running at all.")
    print("     See the detail:   python verify_prototype.py --verbose")
    print("     One-run override: %s=1 (printed, never silent)" % GATE_ENV)
    return False


# ---------------------------------------------------------------------------
# stage 7: the gate itself, so a future edit cannot quietly remove it
# ---------------------------------------------------------------------------
# The gate is only worth having while it is still in the path of every call. A grep
# for "health_gate" would match a commented-out line and would not notice a guard
# that falls through on a red verdict, so the wiring is read from the syntax tree:
# the call, the refusal, and the order against the model client all have to be
# there. --gateselftest then proves the same thing by running it.
# ---------------------------------------------------------------------------

SPENDING_ENTRY_POINTS = (
    "story_forge.py",
    "forge_continuity_repair.py",
    "forge_overlap_repair.py",
    "forge_live_fixture.py",
    "forge_villain_scaffold.py",
)

# What to run at each entry point to reach the gate: every one of these spends a call
# if it is allowed through, which is why the refusal has to come first.
GATE_CALLS = (
    ("story_forge.py", ["--auto", "--batch", "1"]),
    ("forge_continuity_repair.py", ["--apply", "--all"]),
    ("forge_overlap_repair.py", ["--apply", "--limit", "1"]),
    ("forge_live_fixture.py", ["--force-clean"]),
    ("forge_villain_scaffold.py", ["--all", "--apply"]),
)

SCRATCH_FILES = ("FORGE_STATE.json", "style_card.json", "verify_baseline.json",
                 "verify_gate_stamp.json")

# Every file whose change could invalidate the last self-test: the checker itself
# (its verdict IS the gate) and each entry point that is supposed to call it.
GATE_FILES = ("verify_prototype.py",) + SPENDING_ENTRY_POINTS

# The entry point, driven with a client that refuses to exist. Exit 99 means the gate
# let the run through to the call; exit 3 means the gate itself said no.
RUNNER = '''import importlib, sys
import story_forge as sf


def _refuse(*a, **k):
    print("BUILT  RateLimitedGroq() was constructed")
    raise SystemExit(99)


sf.RateLimitedGroq = _refuse
target = sys.argv[1]
mod = importlib.import_module(target[:-3])
sys.argv = [target] + sys.argv[2:]
sys.exit(mod.main())
'''

# The control tree: the gate itself says yes, quickly, so "did the run even get as
# far as the call?" can be answered without waiting a full suite per entry point.
GREEN_STUB = '''"""A stand-in for this file that always says yes. Test scaffolding only."""
import os
import sys

GATE_ENV = "FORGE_SKIP_HEALTHCHECK"


def health_gate(tool):
    if os.environ.get(GATE_ENV):
        print("  NOTE: health check SKIPPED - %s is set." % GATE_ENV)
        return True
    print("  GATE: PASS - stub checker, every stage green")
    return True


if __name__ == "__main__":
    print("GATE: PASS - stub checker, every stage green")
    sys.exit(0)
'''


def _gate_if(test):
    """The gate call inside `if not health_gate(...):`, or None."""
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        inner = test.operand
        if isinstance(inner, ast.Call):
            fn = inner.func
            if (isinstance(fn, ast.Name) and fn.id == "health_gate") or \
                    (isinstance(fn, ast.Attribute) and fn.attr == "health_gate"):
                return inner
    return None


def _builds_client(node):
    """A call that constructs the paced model client, however it is spelled."""
    return isinstance(node, ast.Call) and (
        (isinstance(node.func, ast.Name) and node.func.id == "RateLimitedGroq")
        or (isinstance(node.func, ast.Attribute)
            and node.func.attr == "RateLimitedGroq"))


def _client_helpers(tree):
    """Names of functions that build the client, so a call to one counts as spending."""
    names = set()
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if any(_builds_client(n) for n in ast.walk(fn)):
                names.add(fn.name)
    return names


def gate_wiring():
    """Every spending entry point still refuses before it builds the client.

    Returns a list of problems; empty means the wiring is intact.
    """
    problems = []
    for name in SPENDING_ENTRY_POINTS:
        try:
            with io.open(os.path.join(ROOT, name), encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
        except (OSError, SyntaxError) as exc:
            problems.append("%s: cannot read (%s)" % (name, exc))
            continue
        mains = [n for n in tree.body
                 if isinstance(n, ast.FunctionDef) and n.name == "main"]
        if not mains:
            problems.append("%s: no main() to guard" % name)
            continue
        guard = None
        for node in ast.walk(mains[0]):
            if isinstance(node, ast.If) and _gate_if(node.test) is not None:
                refuses = any(isinstance(s, ast.Return)
                              and isinstance(s.value, ast.Constant)
                              and s.value.value == 3 for s in node.body)
                if refuses:
                    guard = node.lineno
                    break
        if guard is None:
            problems.append("%s: no `if not health_gate(...): return 3` in main()" % name)
            continue
        # The client may be built in main() or inside a helper it calls (the live
        # fixture does that, in derive_clean). Either way the first spending step
        # has to come after the guard.
        helpers = _client_helpers(tree) - {"main"}
        spends = []
        for node in ast.walk(mains[0]):
            if not isinstance(node, ast.Call):
                continue
            if _builds_client(node) or (isinstance(node.func, ast.Name)
                                        and node.func.id in helpers):
                spends.append(node.lineno)
        if not spends:
            problems.append("%s: no model client call left to order the gate against"
                            % name)
        elif min(spends) < guard:
            problems.append("%s: the first spending call is at line %d, before the "
                            "gate at %d" % (name, min(spends), guard))

    try:
        with io.open(os.path.join(ROOT, "verify_prototype.py"), encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
    except (OSError, SyntaxError) as exc:
        problems.append("verify_prototype.py: cannot read (%s)" % exc)
        return problems
    gates = [n for n in tree.body
             if isinstance(n, ast.FunctionDef) and n.name == "health_gate"]
    if not gates:
        return problems + ["health_gate() is gone"]
    asks_the_checker = False
    can_refuse = False
    for node in ast.walk(gates[0]):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id == "run":
            for arg in node.args:
                if isinstance(arg, ast.List) and any(
                        isinstance(e, ast.Constant) and e.value == "--gate"
                        for e in arg.elts):
                    asks_the_checker = True
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Constant) \
                and node.value.value is False:
            can_refuse = True
    if not asks_the_checker:
        problems.append("health_gate() no longer runs verify_prototype.py --gate, so "
                        "it can disagree with this file")
    if not can_refuse:
        problems.append("health_gate() never returns False, so it cannot refuse")
    return problems


# A minimal stand-in for the local corpus. A CI checkout has no forge_samples/
# (it is gitignored on purpose), but the gate self-test drives entry points that
# list that folder and one that copies this exact fixture name. The files carry no
# copied or paraphrased sentences between accounts, so the two offline counts read
# zero on them.
MIN_CORPUS_NAME = ("20261020-211751-rant_confession_revenge-"
                   "a-wedding-the-family-has-argued-about-for-a-year")
MIN_CORPUS = {
    "origin.md": (
        "The bakery on Elm Street opened at seven that Tuesday morning. "
        "I waited outside with my envelope of receipts. "
        "Nobody answered the locked door for forty minutes.\n"),
    "villain_pov.md": (
        "I unlocked the side entrance and switched on the ovens at seven. "
        "The envelope on the counter belonged to the auditor. "
        "I signed for it in the ledger.\n"),
    "bystander_pov.md": (
        "From the bus stop across the road, the shutters stayed down. "
        "The delivery van arrived and parked on the yellow line. "
        "A man in a grey coat waved the driver away.\n"),
    "family.json": json.dumps({"archetype": "rant_confession_revenge"},
                              indent=2) + "\n",
    "bible.json": "{}\n",
}


def _write_min_corpus(samples):
    folder = os.path.join(samples, MIN_CORPUS_NAME)
    os.makedirs(folder, exist_ok=True)
    for name, body in MIN_CORPUS.items():
        with io.open(os.path.join(folder, name), "w", encoding="utf-8") as fh:
            fh.write(body)


def scratch_tree():
    """A throwaway copy of the code and the corpus the checks need. Caller deletes."""
    base = tempfile.mkdtemp(prefix="forge_gate_selftest_")
    for name in sorted(os.listdir(ROOT)):
        src = os.path.join(ROOT, name)
        if os.path.isfile(src) and (name.endswith(".py") or name in SCRATCH_FILES):
            shutil.copy2(src, os.path.join(base, name))
    if os.path.isdir(SAMPLES):
        shutil.copytree(SAMPLES, os.path.join(base, "forge_samples"))
    else:
        _write_min_corpus(os.path.join(base, "forge_samples"))
    with io.open(os.path.join(base, "_gate_runner.py"), "w", encoding="utf-8") as fh:
        fh.write(RUNNER)
    return base


# ---------------------------------------------------------------------------
# stage 10: the self-test runs itself, once per change to the code it proves
# ---------------------------------------------------------------------------
# Stage 7 reads the wiring, but reading is not running: only --gateselftest drives
# the entry points and watches what they do. Asking people to remember to run it
# after touching the gate is the same as not having it - and the change most likely
# to require it (a guard deleted) is exactly the change nobody notices. So the last
# good self-test is stamped against a fingerprint of the code it proved, and a stamp
# that no longer matches sends this checker into the self-test before it can say
# PASS. Because health_gate() runs this file before every paid run, the self-test
# happens by itself, on the very next run, with no one asked to remember anything.
#
# WHAT THE FINGERPRINT COVERS, AND WHY IT MAY BE NARROW. The first version hashed
# the four entry points whole, which is safe and expensive: a comment fixed in
# story_forge.py, 15,000 lines from any guard, bought another four minutes. Hashing
# the gate's shape instead is not weaker, because the shape holds everything the
# self-test can react to: the guard condition, the refusal in its body, every call
# that can construct the model client, the helpers that do the constructing, and
# whether such a call can be reached before the guard. Anything a rewrite does to
# the gate is a change in one of those nodes. Anything that does not touch them
# cannot change whether a red tree is refused, which is the only thing the
# self-test measures. Line numbers are deliberately not hashed: moving the guard
# down a function is not a change; changing it is.
# ---------------------------------------------------------------------------

def _norm(node):
    """A node's shape, including no line numbers - so moving code is not a change."""
    return ast.dump(node, annotate_fields=True, include_attributes=False)


def _stripped_ast(path):
    """This file's syntax with docstrings removed: prose cannot change a verdict."""
    with io.open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                                 ast.ClassDef)) or not node.body:
            continue
        first = node.body[0]
        if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) \
                and isinstance(first.value.value, str):
            node.body = node.body[1:] or [ast.Pass()]
    return _norm(tree)


def entry_surface(name):
    """What the gate is inside one spending entry point, and nothing else."""
    try:
        with io.open(os.path.join(ROOT, name), encoding="utf-8") as fh:
            tree = ast.parse(fh.read())
    except (OSError, SyntaxError) as exc:
        return "unparseable: %s" % exc
    mains = [n for n in tree.body
             if isinstance(n, ast.FunctionDef) and n.name == "main"]
    if not mains:
        return "no main() to guard"
    main = mains[0]
    helpers = sorted(_client_helpers(tree) - {"main"})
    guard, guard_line = None, None
    for node in ast.walk(main):
        if isinstance(node, ast.If) and _gate_if(node.test) is not None:
            guard, guard_line = node, node.lineno
            break
    spends, first_spend = [], None
    for node in ast.walk(main):
        if not isinstance(node, ast.Call):
            continue
        if _builds_client(node) or (isinstance(node.func, ast.Name)
                                    and node.func.id in helpers):
            spends.append(_norm(node.func))
            first_spend = node.lineno if first_spend is None \
                else min(first_spend, node.lineno)
    return "\n".join([
        "guard: " + ("MISSING" if guard is None else _norm(guard.test)),
        "refusal: " + ("MISSING" if guard is None
                       else _norm(ast.Module(body=guard.body, type_ignores=[]))),
        "client helpers: " + ", ".join(helpers),
        "spends: %d [%s]" % (len(spends), " | ".join(sorted(spends))),
        "a spend is reachable before the guard: %s"
        % bool(spends and guard_line is not None and first_spend < guard_line),
    ])


def gate_fingerprint():
    """A digest per gate-relevant file, over the gate's code only (see above)."""
    prints = {}
    for name in GATE_FILES:
        surface = (_stripped_ast(os.path.join(ROOT, name))
                   if name == "verify_prototype.py" else entry_surface(name))
        prints[name] = hashlib.sha256(surface.encode("utf-8", "replace")).hexdigest()
    return prints


def read_stamp():
    try:
        with io.open(STAMP, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def write_stamp(prints, result, fails=None):
    """Record what the self-test just saw, so the next run (and the dashboard) can
    tell proved code from moved code from failed code.

    A FAILURE IS RECORDED TOO. Only writing the stamp on a pass meant the dashboard
    could show "proven" or "not yet", never "ran and said no" - a red self-test left
    no trace at all. It is still not a pass: stamp_state() keeps returning "never"
    for anything but result == "pass", so the next run re-proves it.
    """
    payload = {"result": result,
               "checked": datetime.datetime.now().isoformat(timespec="seconds"),
               "files": prints}
    if fails:
        payload["failed"] = [str(f)[:120] for f in fails]
    try:
        with io.open(STAMP, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, indent=2) + "\n")
    except OSError as exc:
        # A stamp that cannot be written must not become a pass: the next run will
        # simply self-test again, which is the safe way round.
        print("      (could not record the stamp: %s)" % exc)


def stamp_state():
    """('unchanged'|'changed'|'never', the files that differ) against the last pass."""
    was = read_stamp()
    if not was or was.get("result") != "pass":
        return "never", list(GATE_FILES)
    now = gate_fingerprint()
    old = was.get("files") or {}
    changed = [n for n in GATE_FILES if old.get(n) != now.get(n)]
    return ("changed" if changed else "unchanged"), changed


def gate_selftest_stage(verbose=False):
    """Run the gate self-test only when the gate or an entry point has changed."""
    if os.environ.get(SELFTEST_ENV):
        # Inside a scratch copy a self-test is already running; repeating it here
        # would recurse for as long as the copies kept being made.
        print("  %s  %-28s %s" % ("PASS", "gate self-test is current",
                                  "nested copy, not repeated"))
        return True, "nested copy, not repeated"

    state, changed = stamp_state()
    if state == "unchanged":
        when = (read_stamp() or {}).get("checked", "?")
        detail = "not needed: unchanged since %s" % when
        print("  %s  %-28s %s" % ("PASS", "gate self-test is current", detail))
        return True, detail

    why = ("no stamp yet" if state == "never"
           else "%d changed: %s" % (len(changed), ", ".join(changed[:4])))
    print("  ..    %-28s running it now (%s, about 4 min)"
          % ("gate self-test is current", why))
    started = time.time()
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        status = gate_selftest()
    took = time.time() - started
    text = buffer.getvalue()
    if verbose or status != 0:
        print(text.rstrip())
    if status == 0:
        write_stamp(gate_fingerprint(), "pass")
        detail = "ran because %s (%.0fs)" % (why, took)
        print("  %s  %-28s %s" % ("PASS", "gate self-test is current", detail))
        return True, detail
    fails = [l.strip() for l in text.splitlines() if l.strip().startswith("FAIL")]
    # Recorded so the failure outlives this terminal: the stamp then says which code
    # was proved and which tests said no. stamp_state() still treats it as unproved.
    write_stamp(gate_fingerprint(), "fail", fails)
    detail = "self-test failed, so this code is not proved: " + \
             ("; ".join(fails)[:140] if fails else "see above")
    print("  %s  %-28s %s" % ("FAIL", "gate self-test is current", detail))
    return False, detail


def gate_selftest():
    """Prove the gate refuses a red prototype, by building red ones and asking it.

    Offline and free: each entry point is driven with a client that exits the moment
    it is constructed (exit 99), so "the gate refused" (exit 3) can be told apart
    from "the run never got that far" - the failure mode that would let a deleted
    gate look passing. The copies live in a temp directory and are removed again.
    """
    fails = []

    def check(name, ok, detail=""):
        print("  %s  %s%s" % ("PASS" if ok else "FAIL", name,
                              ("  " + str(detail)[:200]) if detail and not ok else ""))
        if not ok:
            fails.append(name)

    base = scratch_tree()          # the real code; its checker really runs
    allowed = scratch_tree()       # the same code behind a gate that always says yes
    env = dict(os.environ)
    env.pop(GATE_ENV, None)          # a bypass in this shell must not fake a pass
    env[SELFTEST_ENV] = "1"           # the copies must not self-test again (recursion)
    env["GROQ_API_KEY"] = "gsk_gate-selftest-not-a-real-key"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    checker = os.path.join(base, "verify_prototype.py")
    try:
        # 1. control: the copy as taken is green, so a later red is the break itself.
        status, text = run(["verify_prototype.py", "--gate"], cwd=base, env=env)
        check("gate: the freshly copied tree passes its own gate",
              status == 0 and "GATE: PASS" in text,
              "exit %d: %s" % (status, exc_line(text)))

        # 2. one genuinely broken stage in that copy turns the checker itself red.
        with io.open(checker, encoding="utf-8") as fh:
            src = fh.read()
        broken = src.replace('"import story_forge, config, "',
                             '"import no_such_module_for_the_gate_selftest"')
        if broken == src:
            check("gate: a broken stage turns the checker red", False,
                  "could not break the copy - the import stage moved, so this test "
                  "no longer proves anything. Update it.")
        else:
            with io.open(checker, "w", encoding="utf-8") as fh:
                fh.write(broken)
            status, text = run(["verify_prototype.py", "--gate"], cwd=base, env=env)
            check("gate: a broken stage turns the checker red",
                  status != 0 and "NOT OK" in text and "modules import" in text,
                  "exit %d: %s" % (status, exc_line(text)))

        # 3. every entry point refuses that red tree before the call, through its
        #    REAL health_gate() - so deleting the call shows up here as exit 99.
        for tool, argv in GATE_CALLS:
            status, text = run(["_gate_runner.py", tool] + argv, cwd=base, env=env)
            check("gate: %s refuses a red prototype" % tool,
                  status == 3 and "REFUSED" in text and "BUILT" not in text,
                  "exit %d: %s" % (status, exc_line(text)))

        # 4. the control: with the gate answering yes, the same argv does reach the
        #    call (exit 99), so test 3 measured the gate and not an early return.
        with io.open(os.path.join(allowed, "verify_prototype.py"), "w",
                     encoding="utf-8") as fh:
            fh.write(GREEN_STUB)
        for tool, argv in GATE_CALLS:
            status, text = run(["_gate_runner.py", tool] + argv, cwd=allowed, env=env)
            check("gate: %s reaches the call when the gate allows it" % tool,
                  status == 99 and "BUILT" in text,
                  "exit %d (99 = the call was reached): %s"
                  % (status, exc_line(text)))
    finally:
        shutil.rmtree(base, ignore_errors=True)
        shutil.rmtree(allowed, ignore_errors=True)

    print()
    if fails:
        print("VERDICT: NOT OK - %d gate self-test(s) failed" % len(fails))
        return 1
    print("all gate self-tests passed: a red prototype cannot spend a call")
    return 0


def load_baseline():
    try:
        with io.open(BASELINE, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def compare(baseline, kind, now):
    """What moved, said in words. Empty list means nothing did."""
    was = (baseline or {}).get(kind)
    if not was:
        return []
    moves = []
    for key in sorted(set(was) | set(now)):
        if key == "dirty":
            added = sorted(set(now.get(key, [])) - set(was.get(key, [])))
            gone = sorted(set(was.get(key, [])) - set(now.get(key, [])))
            for name in added:
                moves.append("%s: NEW dirty family %s" % (kind, name))
            for name in gone:
                moves.append("%s: no longer dirty %s" % (kind, name))
        elif was.get(key) != now.get(key):
            moves.append("%s: %s %s -> %s"
                         % (kind, key, was.get(key), now.get(key)))
    return moves


def main():
    ap = argparse.ArgumentParser(description="Offline health check for the forge "
                                             "prototype: no key, no calls, no writes.")
    ap.add_argument("--record", action="store_true",
                    help="store today's corpus numbers as the baseline to compare "
                         "against next time")
    ap.add_argument("--verbose", action="store_true",
                    help="print each stage's raw output as it runs")
    ap.add_argument("--gate", action="store_true",
                    help="the pre-run gate: stage lines and the verdict only")
    ap.add_argument("--gateselftest", action="store_true",
                    help="prove the gate refuses a red prototype: builds throwaway "
                         "copies, spends nothing, needs no key")
    args = ap.parse_args()

    if args.gateselftest:
        print("Gate self-test: does a red prototype really get refused?")
        print()
        status = gate_selftest()
        if status == 0:                  # a manual run clears the stamp too
            write_stamp(gate_fingerprint(), "pass")
        return status

    if args.gate:
        print("Health check (gate mode: no key, no calls, no writes)")
    else:
        print("Verifying the forge prototype (offline: no API key, no model calls, "
              "no reports written)")
        print("root: %s" % ROOT)
    print()

    before = tree_hash()
    results = []          # (name, ok, detail)

    def stage(name, args_, ok_test, detail_of):
        started = time.time()
        status, text = run(args_)
        took = time.time() - started
        ok = ok_test(status, text)
        detail = detail_of(status, text) + " (%.1fs)" % took
        results.append((name, ok, detail))
        print("  %s  %-28s %s" % ("PASS" if ok else "FAIL", name, detail))
        if args.verbose or not ok:
            print("-" * 72)
            print(text.strip())
            print("-" * 72)
        return text

    # 1 ------------------------------------------------------------ imports
    stage("modules import", ["-c", "import story_forge, config, "
                                  "forge_continuity_repair, forge_villain_padding, "
                                  "forge_live_fixture as f; "
                                  "assert hasattr(story_forge, 'continuity_claims') "
                                  "and hasattr(story_forge, 'continuity_ownership') "
                                  "and hasattr(forge_villain_padding, 'clean') "
                                  "and callable(f.main)"],
          lambda s, t: s == 0,
          lambda s, t: "story_forge, config, both repair tools and the filler "
                       "cleaner load" if s == 0
          else "import failed: " + exc_line(t))

    # 2 --------------------------------------------------------- forge selftest
    stage("forge selftest", ["story_forge.py", "--selftest"],
          lambda s, t: s == 0 and "all selftest checks passed" in t,
          lambda s, t: ("%d checks, %d fail" % count_checks(t)) if s == 0
          else "exit %d: %s" % (s, exc_line(t)))

    # 3 ------------------------------------------------------ repair selfcheck
    stage("repair selfcheck", ["forge_continuity_repair.py", "--selfcheck"],
          lambda s, t: s == 0 and "all selfcheck checks passed" in t,
          lambda s, t: ("%d checks, %d fail" % count_checks(t)) if s == 0
          else "exit %d: %s" % (s, exc_line(t)))

    # 4 ----------------------------------------------------- fixture selfcheck
    stage("fixture selfcheck", ["forge_live_fixture.py", "--selfcheck"],
          lambda s, t: s == 0 and "0 fail" in t,
          lambda s, t: next((l.strip() for l in t.splitlines()
                             if l.startswith("selfcheck:")), "exit %d" % s))

    # 5 ----------------------------------------------------- padding selfcheck
    # The filler cleaner deletes sentences. Its guards exist so it cannot delete a
    # fact, and nothing else in this file would notice if they were quietly removed.
    stage("padding selfcheck", ["forge_villain_padding.py", "--selfcheck"],
          lambda s, t: s == 0 and "0 fail" in t,
          lambda s, t: ("%d checks, %d fail" % count_checks(t)) if s == 0
          else "exit %d: %s" % (s, exc_line(t)))

    # 6 ----------------------------------------------------- selfref selfcheck
    # The re-attribution pass rewrites one of the account's own sentences, and it can
    # refuse. Its guards are what stop it handing a sentence about her to him, so they
    # are re-proved here rather than trusted.
    stage("selfref selfcheck", ["forge_villain_selfref.py", "--selfcheck"],
          lambda s, t: s == 0 and "0 fail" in t,
          lambda s, t: ("%d checks, %d fail" % count_checks(t)) if s == 0
          else "exit %d: %s" % (s, exc_line(t)))

    # 7 ------------------------------------------------------------ no writes
    after = tree_hash()
    same = before == after
    results.append(("nothing was written", same,
                    "forge_samples/ hashes the same before and after"
                    if same else "CHANGED: %s -> %s" % (before, after)))
    print("  %s  %-28s %s" % ("PASS" if same else "FAIL", "nothing was written",
                              results[-1][2]))

    # 8 ---------------------------------------------------- repeatable counts
    corpus = {}
    repeatable = True
    for kind, flag in (("thefts", "--ownership"), ("claims", "--claims")):
        runs = []
        for _ in range(2):
            status, text = run(["forge_continuity_repair.py", flag, "--all"])
            runs.append(parse_count(text, kind))
        same = runs[0] == runs[1]
        repeatable = repeatable and same
        corpus[kind] = runs[0]
        if not same:
            print("      %s disagreed with itself: %s vs %s" % (kind, runs[0], runs[1]))
    results.append(("count is repeatable", repeatable,
                    "two runs agree: %d theft(s), %d claim(s)"
                    % (corpus["thefts"].get("total", -1),
                       corpus["claims"].get("total", -1))))
    print("  %s  %-28s %s" % ("PASS" if repeatable else "FAIL", "count is repeatable",
                              results[-1][2]))

    # 9 ----------------------------------------------------------- gate wiring
    problems = gate_wiring()
    wired = not problems
    detail = ("%d entry points refuse before they build the client"
              % len(SPENDING_ENTRY_POINTS) if wired else "; ".join(problems)[:200])
    results.append(("gate is wired", wired, detail))
    print("  %s  %-28s %s" % ("PASS" if wired else "FAIL", "gate is wired", detail))

    # 10 ------------------------------------------------ self-test, when it is due
    ok, detail = gate_selftest_stage(args.verbose)
    results.append(("gate self-test is current", ok, detail))


    # ------------------------------------------------------------- the corpus
    t, c = corpus["thefts"], corpus["claims"]
    baseline = load_baseline()
    moves = []
    if baseline:
        for kind in ("thefts", "claims"):
            moves += compare(baseline, kind, corpus[kind])

    if args.gate:
        print()
        if moves and not args.record:
            print("  note: the corpus moved since the baseline (%d move(s)); run "
                  "verify_prototype.py for the list" % len(moves))
    else:
        print()
        print("Corpus, counted from the text on disk (read-only):")
        print("  copies   %d in %s, %d read zero"
              % (t.get("total", -1), families(t.get("seen", -1)), t.get("clean", -1)))
        print("  claims   %d in %s, %d read zero, %d shown as possible"
              % (c.get("total", -1), families(c.get("seen", -1)), c.get("clean", -1),
                 c.get("possible", -1)))
        for kind, got in (("thefts", t), ("claims", c)):
            if got.get("dirty"):
                print("  %-8s holding: %s" % (kind, ", ".join(got["dirty"])))
        print()
        if PLANTED in t.get("dirty", []):
            print("  note: %s is the fixture with the thefts planted in it on "
                  "purpose - its copies are expected, not a fault" % PLANTED)
            print()

        if args.record:
            payload = {"recorded": datetime.datetime.now().isoformat(timespec="seconds"),
                       "thefts": t, "claims": c}
            with io.open(BASELINE, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
            print("Baseline recorded in %s" % os.path.basename(BASELINE))
        elif not baseline:
            print("No baseline recorded yet - run --record to accept today's numbers "
                  "and have the next run compare against them.")
        elif not moves:
            print("Against the baseline of %s: nothing moved."
                  % (baseline or {}).get("recorded", "?"))
        else:
            print("Against the baseline of %s:"
                  % (baseline or {}).get("recorded", "?"))
            for line in moves:
                print("  MOVED  " + line)

    # -------------------------------------------------------------- verdict
    failed = [name for name, ok, _ in results if not ok]
    print()
    if failed:
        print("VERDICT: NOT OK - %d of %d check(s) failed: %s"
              % (len(failed), len(results), ", ".join(failed)))
        return 1
    if args.gate:
        print("GATE: PASS - %d of %d checks" % (len(results), len(results)))
        return 0
    tail = "" if (args.record or not moves) else " (the corpus moved - see above)"
    print("VERDICT: PROTOTYPE OK - %d of %d checks passed%s"
          % (len(results), len(results), tail))
    return 0


if __name__ == "__main__":
    sys.exit(main())
