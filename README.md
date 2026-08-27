# sabot

**Prove a test suite can go red before trusting its green.**

A *sabot* is the wooden shoe thrown into the machinery — the origin of the
word *sabotage*. That is exactly what this tool does, on purpose, under
supervision: it breaks a rule you believe your tests guard, runs your suite,
and reports whether anything noticed. Then it puts everything back and proves
it did.

- **The question it answers:** *if this rule were broken on purpose, would
  any test notice?*
- **Its blind spot, stated up front:** it proves your tests **can** fail, not
  that they are *correct* — and a mutation that changes no behaviour reads as
  NOT CAUGHT, indicting a perfectly healthy suite. The canary validates the
  runner; nothing validates your mutation. That judgement stays with you.
- It keeps no state. Run it twice with nothing fixed and it fails twice.

## Why this exists

In one week of applying this pattern by hand across two codebases, it found:

- **A money constant nothing was holding.** Changing a delivery fee from 550
  to 551 cents passed the entire suite, because every fee assertion
  read the constant and compared it against itself — move it and both sides
  of the equation move.
- **A branch that had never run.** A rule that refuses to resolve an
  ambiguous account number ("getting it wrong bills a stranger") survived
  being replaced with `return first_match`, because no test fixture contained
  a collision. The suite was green; the guard had never fired.
- **Tests that were green for unrelated reasons.** Two tests passed with
  their rule disabled — one only checked that a wrong answer was *absent*,
  never that a right answer was *present*.
- **Invalid controls, three times, all mine.** A sabotage that lowercased a
  string just before it was uppercased (a no-op read as a missing test); a
  sabotage that replaced a literal existing only in a *different view* of the
  same page (the mutation never touched the code the test guards); and a
  neutered guard that stopped the package compiling, making every case
  return non-zero and the runner report 10/10 CAUGHT while verifying
  nothing.

The last three are why sabot is a tool rather than a snippet: the pattern's
failure modes are subtle enough that the harness itself needs guarding.

## The rules baked in

1. **The anchor must exist, exactly once.** Zero hits is a control that never
   ran; two hits mutates something you did not intend. Both are findings, not
   passes. (`all = true` opts into replace-all when you mean it.)
2. **The mutated file must still load.** A red suite over a file that no
   longer parses proves you broke the *file*, not the behaviour. Every
   mutation runs a `parse` command first; failure is INVALID, never CAUGHT.
3. **A canary mutation must NOT be caught.** An inert edit the suite somehow
   flags means the runner is broken and the whole run is VOID. A run with no
   canary fails by default — a runner that has never been validated is not
   evidence.
4. **Restore is unconditional and verified.** Originals are held in memory,
   written back in a `finally`, compared byte-for-byte, and the baseline
   suite is re-run at the end. A harness that leaves the tree mutated is
   worse than no harness.
5. **One invocation per case.** Output and exit status are captured together,
   because a harness that runs the suite twice — once for output, once for
   status — can consume the very alarm it is measuring.

## Try it

```
python sabot.py example/sabot.toml
```

The example is a tiny billing module with a good suite. sabot breaks the
delivery fee and the quantity multiplication, watches the right test catch
each, confirms the canary is ignored, and restores:

```
baseline: suite GREEN

RULE                                          VERDICT
---------------------------------------------------------------------------
the delivery fee is what we told the client   CAUGHT   [by: test_delivery_fee_is_550]
quantity multiplies the line                  CAUGHT   [by: test_quantity_multiplies]
CANARY -- must NOT be caught                  canary correctly ignored

restored: suite GREEN
```

The walkthrough cannot rot: `tests/test_sabot.py` runs it end-to-end.

## Point it at your own code

```toml
[sabot]
suite = "python -m pytest -q"          # the command that must go red
cwd = "."                              # relative to this config file
parse = "python -c \"import mymodule\"" # load check run before each suite pass
require_canary = true                  # a run without one fails, on purpose

[[mutation]]
label = "the discount is applied"
file = "mymodule.py"
find = "total * (1 - discount)"
replace = "total"
expect = "test_discount"               # optional: the test that SHOULD catch it

[[mutation]]
label = "CANARY -- must NOT be caught"
canary = true
file = "mymodule.py"
find = "def price(total, discount):"
replace = "def price(total, discount):\n    _canary = 1"
```

`expect` is advisory by default — a mutation caught by an unrelated test is
reported as `CAUGHT (wrong test)`, which usually means your unit coverage is
thinner than it looks. `--strict` makes that binding. Failure names are
extracted with `fail_patterns` (defaults cover pytest's `FAILED name` and the
`FAIL  name --` style some node harnesses print); a red suite with no
matching name is `CAUGHT (unattributed)` so a wrong pattern cannot pass
silently as attribution.

**Exit codes:** `0` everything caught, canary clean · `1` findings (NOT
CAUGHT, INVALID, anchor problems, RUN VOID, no canary, or wrong-test under
`--strict`) · `2` could not run (baseline red, restore failed, bad config).

## It runs on itself

```
python sabot.py sabot.selfcheck.toml
```

Three of sabot's own rules are broken in turn — the ambiguous-anchor refusal,
the broken-file INVALID verdict, the no-canary failure — and sabot's own
suite catches each, with a canary proving the run could tell the difference.

## What it is not

Not a mutation-testing framework in the mutmut/cosmic-ray sense: those
generate thousands of mutants automatically and measure a score. sabot is the
opposite trade — a *handful* of mutations you write yourself, each one a rule
you would be embarrassed to ship broken, run as a gate with the harness's own
failure modes guarded. Auto-generated mutants tell you about coverage;
hand-written ones tell you whether the promise you made a client is actually
held by anything.

Requires Python 3.11+ (stdlib only — `tomllib` is the one dependency and it
ships with Python).
