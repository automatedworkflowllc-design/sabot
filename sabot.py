#!/usr/bin/env python
"""sabot -- prove a test suite can go red before trusting its green.

THE QUESTION IT ANSWERS: if this rule were broken on purpose, would any test
notice? A suite full of real assertions can still never touch the behaviour a
product actually ships -- the only way to know is to break the behaviour and
watch what the suite says.

THE BLIND SPOT, stated up front because every tool has one: sabot proves your
tests CAN fail, not that they are correct -- and a mutation that changes no
behaviour reads as NOT CAUGHT, indicting a perfectly healthy suite. The canary
validates the runner; NOTHING here validates that your mutation was
meaningful. That judgement stays with you.

It keeps no watermark. Run it twice with nothing fixed and it fails twice.

The rules baked in, each one paid for on a real defect:

  1. THE ANCHOR MUST EXIST, EXACTLY ONCE. A find-string that matches nothing
     mutates nothing and the green result is a lie about a run that never
     happened. One that matches twice mutates something you did not intend.
     (A sabotage once replaced a literal that existed only in a different
     view of the same page -- the report said "the suite cannot see its own
     headline defect" and the truth was the mutation never touched the code
     the test guards.)
  2. THE MUTATED FILE MUST STILL LOAD. A red suite over a file that no longer
     parses proves you broke the FILE, not the behaviour -- every case fails,
     the runner reports everything CAUGHT, and it has verified nothing. Each
     mutation runs a parse/load check first; failure is INVALID, not CAUGHT.
  3. A CANARY MUTATION MUST *NOT* BE CAUGHT. An inert edit (an unused
     variable) that the suite somehow flags means the runner itself is broken
     and the whole run is VOID rather than reassuring. A run with no canary
     is unvalidated and fails by default (require_canary = false to override,
     eyes open).
  4. RESTORE IS UNCONDITIONAL AND VERIFIED. Originals are held in memory,
     written back in a finally, read back and compared byte-for-byte, and the
     baseline suite is re-run at the end. A harness that leaves the tree
     mutated is worse than no harness.
  5. ONE INVOCATION PER CASE. Output and exit status are captured together,
     because a harness that runs the tool twice -- once for output, once for
     status -- can consume the very alarm it is measuring.

Config (TOML):

    [sabot]
    suite = "python -m pytest -q"        # required: command that must go red
    cwd = "."                            # relative to this config file
    parse = "python -c \"import target\"" # optional load check, per-run default
    fail_patterns = ["^FAILED\\s+(\\S+)"] # optional; defaults cover pytest+node
    timeout = 600
    require_canary = true

    [[mutation]]
    label = "the discount is applied"
    file = "target.py"                    # relative to cwd
    find = "total * (1 - discount)"
    replace = "total"
    expect = "test_discount"              # optional: regex a failing test must match

    [[mutation]]
    label = "CANARY -- must NOT be caught"
    canary = true
    file = "target.py"
    find = "def price(total, discount):"
    replace = "def price(total, discount):\n    _canary = 1"

Exit codes: 0 all mutations caught and canary clean; 1 findings (NOT CAUGHT,
INVALID, ANCHOR MISSED/AMBIGUOUS, RUN VOID, missing canary, or -- with
--strict -- caught by the wrong test); 2 could not run (baseline red before
starting, restore failed, config unusable).
"""
import argparse
import os
import re
import subprocess
import sys

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover -- Python < 3.11
    tomllib = None

DEFAULT_FAIL_PATTERNS = [
    r"^FAILED\s+(\S+)",          # pytest
    r"^FAIL\s+(.+?)(?:\s+--|$)", # the node suite style this grew up against
]

# Row verdicts. Strings, because the report is for a human first.
CAUGHT = "CAUGHT"
CAUGHT_WRONG = "CAUGHT (wrong test)"
CAUGHT_UNATTRIBUTED = "CAUGHT (unattributed)"
NOT_CAUGHT = "*** NOT CAUGHT ***"
ANCHOR_MISSED = "ANCHOR MISSED"
ANCHOR_AMBIGUOUS = "ANCHOR AMBIGUOUS"
INVALID = "INVALID (broke the file)"
CANARY_OK = "canary correctly ignored"
CANARY_CAUGHT = "RUN VOID -- canary CAUGHT"


class ConfigError(Exception):
    pass


def _run(cmd, cwd, timeout):
    """One invocation, output and status captured together (rule 5).
    encoding forced to utf-8: text=True decodes with the Windows codepage and
    has produced false alarms against correct output before."""
    try:
        p = subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, "(timeout after %ss)" % timeout
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def failing_names(output, patterns):
    names = []
    for pat in patterns:
        for m in re.finditer(pat, output, re.M):
            g = m.group(1).strip()
            if g and g not in names:
                names.append(g)
    return names


def load_config(path):
    if tomllib is None:
        raise ConfigError("sabot needs Python 3.11+ (tomllib)")
    with open(path, "rb") as f:
        cfg = tomllib.load(f)
    base = cfg.get("sabot")
    if not isinstance(base, dict) or "suite" not in base:
        raise ConfigError("config needs a [sabot] table with a `suite` command")
    here = os.path.dirname(os.path.abspath(path))
    cwd = os.path.normpath(os.path.join(here, base.get("cwd", ".")))
    muts = cfg.get("mutation", [])
    if not muts:
        raise ConfigError("no [[mutation]] entries -- nothing to prove")
    for i, m in enumerate(muts):
        for key in ("label", "file", "find", "replace"):
            if key not in m:
                raise ConfigError("mutation %d is missing `%s`" % (i + 1, key))
    return {
        "suite": base["suite"],
        "cwd": cwd,
        "parse": base.get("parse"),
        "fail_patterns": base.get("fail_patterns", DEFAULT_FAIL_PATTERNS),
        "timeout": base.get("timeout", 600),
        "require_canary": base.get("require_canary", True),
        "mutations": muts,
    }


def run_config(cfg, strict=False, log=print):
    """Returns (exit_code, rows). rows = [(label, verdict, detail)]."""
    cwd, timeout = cfg["cwd"], cfg["timeout"]
    rows = []

    # Read every target up front; a file we cannot read is exit 2, not a row.
    originals = {}
    for m in cfg["mutations"]:
        f = m["file"]
        if f not in originals:
            p = os.path.join(cwd, f)
            try:
                with open(p, encoding="utf-8") as fh:
                    originals[f] = fh.read()
            except OSError as e:
                log("ABORT: cannot read %s (%s)" % (f, e))
                return 2, rows

    code, out = _run(cfg["suite"], cwd, timeout)
    if code != 0:
        log("ABORT: the suite is not green before we start:")
        log((out or "").strip()[-800:])
        return 2, rows
    log("baseline: suite GREEN\n")

    def write(f, text):
        with open(os.path.join(cwd, f), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)

    saw_canary = False
    for m in cfg["mutations"]:
        label, f = m["label"], m["file"]
        src = originals[f]
        n = src.count(m["find"])
        if n == 0:
            rows.append((label, ANCHOR_MISSED, "0 hits -- control not run"))
            continue
        if n > 1 and not m.get("all"):
            rows.append((label, ANCHOR_AMBIGUOUS,
                         "%d hits; set all = true only if you mean it" % n))
            continue

        mutated = (src.replace(m["find"], m["replace"]) if m.get("all")
                   else src.replace(m["find"], m["replace"], 1))
        write(f, mutated)
        try:
            parse = m.get("parse", cfg["parse"])
            if parse:
                pc, po = _run(parse, cwd, timeout)
                if pc != 0:
                    rows.append((label, INVALID, (po or "").strip()[:160]))
                    continue
            sc, sout = _run(cfg["suite"], cwd, timeout)
            if sc is None:
                rows.append((label, INVALID, sout))
                continue
            names = failing_names(sout, cfg["fail_patterns"])

            if m.get("canary"):
                saw_canary = True
                if sc == 0:
                    rows.append((label, CANARY_OK, ""))
                else:
                    rows.append((label, CANARY_CAUGHT, "; ".join(names) or
                                 "suite red with no named failure"))
                continue

            if sc == 0:
                rows.append((label, NOT_CAUGHT, ""))
            elif m.get("expect") and not any(
                    re.search(m["expect"], nm) for nm in names):
                rows.append((label, CAUGHT_WRONG,
                             "expected /%s/, got: %s" % (m["expect"],
                             "; ".join(names[:3]) or "(none named)")))
            elif not names:
                rows.append((label, CAUGHT_UNATTRIBUTED,
                             "suite red but no failing test matched "
                             "fail_patterns -- check them"))
            else:
                rows.append((label, CAUGHT, "by: " + names[0]))
        finally:
            # No `return` in a finally: it would swallow an in-flight
            # exception, which is precisely the moment restore matters most.
            write(f, src)
            with open(os.path.join(cwd, f), encoding="utf-8") as fh:
                restore_failed = fh.read() != src
        if restore_failed:
            log("ABORT: %s did not restore byte-for-byte" % f)
            return 2, rows

    # Rule 4's second half: the tree must be green again, proven not assumed.
    code, out = _run(cfg["suite"], cwd, timeout)
    if code != 0:
        log("ABORT: suite is RED after restore -- the tree is not clean:")
        log((out or "").strip()[-800:])
        return 2, rows

    width = max(len(r[0]) for r in rows) + 2
    log("%-*s %s" % (width, "RULE", "VERDICT"))
    log("-" * (width + 48))
    for label, verdict, detail in rows:
        log("%-*s %s%s" % (width, label, verdict,
                           ("   [" + detail + "]") if detail else ""))
    log("\nrestored: suite GREEN")

    bad = {NOT_CAUGHT, ANCHOR_MISSED, ANCHOR_AMBIGUOUS, INVALID, CANARY_CAUGHT}
    if strict:
        bad |= {CAUGHT_WRONG, CAUGHT_UNATTRIBUTED}
    failed = any(v in bad for _, v, _ in rows)
    if cfg["require_canary"] and not saw_canary:
        log("\nNO CANARY: a run whose runner was never validated is not "
            "evidence. Add a canary = true mutation, or set "
            "require_canary = false with your eyes open.")
        failed = True
    return (1 if failed else 0), rows


def main(argv=None):
    ap = argparse.ArgumentParser(prog="sabot", description=__doc__.split("\n")[0])
    ap.add_argument("config", help="path to a sabot TOML config")
    ap.add_argument("--strict", action="store_true",
                    help="a mutation caught by the wrong test also fails")
    args = ap.parse_args(argv)
    try:
        cfg = load_config(args.config)
    except (ConfigError, OSError) as e:
        print("sabot: %s" % e)
        return 2
    code, _ = run_config(cfg, strict=args.strict)
    return code


if __name__ == "__main__":
    sys.exit(main())
