"""sabot's own suite -- and it holds the runner to its own rules.

Every case builds a throwaway workspace with a tiny target and a FAKE suite (a
python script that checks the target and prints pytest-shaped FAILED lines),
so no test here spawns pytest inside pytest. The fake is the point: it lets us
make the suite lie, crash, time out, and pass -- all the shapes a real suite
can take -- and assert what sabot says about each.

The meta-rule this file must satisfy (it is the tool's whole thesis): every
verdict sabot can emit is produced at least once here, INCLUDING the ones that
mean "this run proved nothing" -- because a runner whose failure modes have
never been seen is exactly what sabot exists to catch.
"""
import io
import os
import sys
import textwrap

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sabot  # noqa: E402


TARGET = textwrap.dedent("""\
    def price(total, discount):
        return total * (1 - discount)

    def fee(kind):
        return 550 if kind == 'delivery' else 0
    """)

# The fake suite: real checks, pytest-shaped output, one process.
SUITE = textwrap.dedent("""\
    import target
    bad = []
    if target.price(100, 0.1) != 90.0:
        bad.append('test_discount')
    if target.fee('delivery') != 550 or target.fee('pickup') != 0:
        bad.append('test_fee')
    for b in bad:
        print('FAILED ' + b)
    print('%d passed' % (2 - len(bad)))
    raise SystemExit(1 if bad else 0)
    """)


def workspace(tmp_path, target=TARGET, suite=SUITE):
    (tmp_path / "target.py").write_text(target, encoding="utf-8")
    (tmp_path / "suite.py").write_text(suite, encoding="utf-8")
    return tmp_path


def config(tmp_path, mutations, **base):
    cfg = {
        "suite": sys.executable + " suite.py",
        "cwd": str(tmp_path),
        "parse": sys.executable + ' -c "import target"',
        "fail_patterns": sabot.DEFAULT_FAIL_PATTERNS,
        "timeout": 60,
        "require_canary": base.pop("require_canary", False),
        "mutations": mutations,
    }
    cfg.update(base)
    return cfg


CANARY = {"label": "canary", "canary": True, "file": "target.py",
          "find": "def fee(", "replace": "_inert = 1\ndef fee("}


def run(tmp_path, mutations, strict=False, **base):
    lines = []
    code, rows = sabot.run_config(config(tmp_path, mutations, **base),
                                  strict=strict, log=lines.append)
    return code, {label: (v, d) for label, v, d in rows}, "\n".join(lines)


def test_a_real_break_is_caught_and_attributed(tmp_path):
    workspace(tmp_path)
    code, rows, _ = run(tmp_path, [
        {"label": "discount applies", "file": "target.py",
         "find": "total * (1 - discount)", "replace": "total",
         "expect": "test_discount"},
    ])
    assert rows["discount applies"][0] == sabot.CAUGHT
    assert "test_discount" in rows["discount applies"][1]
    assert code == 0


def test_an_unguarded_rule_is_named_not_caught(tmp_path):
    # The fake suite never checks the pickup fee being ZERO specifically
    # against a changed constant of 551 -- yes it does (fee test). Use a
    # mutation the suite genuinely cannot see: a comment-level behaviour.
    workspace(tmp_path, target=TARGET + "\ndef untested():\n    return 7\n")
    code, rows, _ = run(tmp_path, [
        {"label": "nothing guards untested()", "file": "target.py",
         "find": "return 7", "replace": "return 8"},
    ])
    assert rows["nothing guards untested()"][0] == sabot.NOT_CAUGHT
    assert code == 1


def test_a_missing_anchor_is_a_missed_control_not_a_pass(tmp_path):
    workspace(tmp_path)
    code, rows, _ = run(tmp_path, [
        {"label": "typo'd anchor", "file": "target.py",
         "find": "totall * (1 - discount)", "replace": "total"},
    ])
    assert rows["typo'd anchor"][0] == sabot.ANCHOR_MISSED
    assert code == 1


def test_an_ambiguous_anchor_is_refused(tmp_path):
    workspace(tmp_path)
    code, rows, _ = run(tmp_path, [
        {"label": "two hits", "file": "target.py",
         "find": "return", "replace": "return  # nope --"},
    ])
    assert rows["two hits"][0] == sabot.ANCHOR_AMBIGUOUS
    assert code == 1


def test_a_sabotage_that_breaks_the_file_is_INVALID_never_caught(tmp_path):
    """Rule 2, the sharpest lesson: a red over an unparseable file verifies
    nothing. The mutation here deletes a colon; the suite would go red, but
    for the wrong reason, and sabot must say INVALID instead."""
    workspace(tmp_path)
    code, rows, _ = run(tmp_path, [
        {"label": "broken file", "file": "target.py",
         "find": "def price(total, discount):",
         "replace": "def price(total, discount)"},
    ])
    assert rows["broken file"][0] == sabot.INVALID
    assert code == 1


def test_the_canary_validates_the_runner_both_ways(tmp_path):
    workspace(tmp_path)
    # Clean canary: inert edit, suite stays green, run stays valid.
    code, rows, _ = run(tmp_path, [
        {"label": "discount applies", "file": "target.py",
         "find": "total * (1 - discount)", "replace": "total"},
        dict(CANARY),
    ])
    assert rows["canary"][0] == sabot.CANARY_OK
    assert code == 0

    # Caught canary: a suite that flags ANY byte changing (the first version
    # of this test looked for a marker word the canary edit did not remove,
    # so it "detected any change" while detecting almost none -- the test was
    # the defect, sabot was right) flags the inert edit too, and the run is
    # VOID rather than reassuring.
    ws2 = tmp_path / "void"
    ws2.mkdir()
    sniff = textwrap.dedent("""\
        import io
        src = io.open('target.py', encoding='utf-8').read()
        ref = io.open('pristine.py', encoding='utf-8').read()
        if src == ref:
            print('1 passed'); raise SystemExit(0)
        print('FAILED test_anything_changed'); raise SystemExit(1)
        """)
    (ws2 / "target.py").write_text(TARGET, encoding="utf-8")
    (ws2 / "pristine.py").write_text(TARGET, encoding="utf-8")
    (ws2 / "suite.py").write_text(sniff, encoding="utf-8")
    code2, rows2, _ = run(ws2, [dict(CANARY)])
    assert rows2["canary"][0] == sabot.CANARY_CAUGHT
    assert code2 == 1


def test_a_run_with_no_canary_fails_by_default(tmp_path):
    workspace(tmp_path)
    code, rows, out = run(tmp_path, [
        {"label": "discount applies", "file": "target.py",
         "find": "total * (1 - discount)", "replace": "total"},
    ], require_canary=True)
    assert rows["discount applies"][0] == sabot.CAUGHT
    assert code == 1 and "NO CANARY" in out


def test_caught_by_the_wrong_test_is_reported_and_strict_fails_it(tmp_path):
    workspace(tmp_path)
    mut = [{"label": "fee reaches the bill", "file": "target.py",
            "find": "550 if kind == 'delivery'", "replace": "0 if kind == 'delivery'",
            "expect": "test_delivery_total"}]   # no such test; test_fee catches it
    code, rows, _ = run(tmp_path, mut)
    assert rows["fee reaches the bill"][0] == sabot.CAUGHT_WRONG
    assert code == 0                            # advisory by default
    code_s, rows_s, _ = run(tmp_path, mut, strict=True)
    assert rows_s["fee reaches the bill"][0] == sabot.CAUGHT_WRONG
    assert code_s == 1                          # binding under --strict


def test_a_red_baseline_aborts_before_any_mutation(tmp_path):
    workspace(tmp_path, target=TARGET.replace("(1 - discount)", "(1 + discount)"))
    code, rows, out = run(tmp_path, [
        {"label": "never runs", "file": "target.py",
         "find": "def fee(", "replace": "def fee("}])
    assert code == 2 and not rows and "not green before" in out


def test_restore_is_byte_for_byte_even_when_the_suite_crashes(tmp_path):
    """Rule 4: the finally must hold when the suite command itself explodes
    mid-run (here: the suite deletes itself after baseline, so the mutation
    pass gets a hard OS error rather than a test failure)."""
    self_destruct = textwrap.dedent("""\
        import io, os, sys
        src = io.open('target.py', encoding='utf-8').read()
        if 'MUTATED' not in src:
            print('1 passed')
            os.replace('suite.py', 'suite.gone')   # sabotage the NEXT run
            raise SystemExit(0)
        print('FAILED test_x'); raise SystemExit(1)
        """)
    (tmp_path / "target.py").write_text(TARGET, encoding="utf-8")
    (tmp_path / "suite.py").write_text(self_destruct, encoding="utf-8")
    original = (tmp_path / "target.py").read_text(encoding="utf-8")
    code, rows, _ = run(tmp_path, [
        {"label": "x", "file": "target.py",
         "find": "def fee(", "replace": "# MUTATED\ndef fee("}])
    # Whatever verdict came out of the wreckage, the target was restored.
    assert (tmp_path / "target.py").read_text(encoding="utf-8") == original
    assert code == 2   # the post-restore baseline cannot pass; sabot says so


def test_utf8_suite_output_does_not_mojibake_the_failure_names(tmp_path):
    """text=True decodes with the Windows codepage; sabot forces utf-8. A
    suite whose failure line carries an em dash must still be attributed."""
    dash_suite = textwrap.dedent("""\
        import sys, target
        sys.stdout.reconfigure(encoding='utf-8')
        if target.price(100, 0.1) != 90.0:
            print('FAILED test_discount \\u2014 wrong total')
            raise SystemExit(1)
        print('1 passed'); raise SystemExit(0)
        """)
    workspace(tmp_path, suite=dash_suite)
    code, rows, _ = run(tmp_path, [
        {"label": "discount", "file": "target.py",
         "find": "total * (1 - discount)", "replace": "total",
         "expect": "test_discount"}])
    assert rows["discount"][0] == sabot.CAUGHT
    assert code == 0


def test_config_validation_names_what_is_missing(tmp_path):
    import pytest
    bad = tmp_path / "bad.toml"
    bad.write_text('[sabot]\ncwd = "."\n', encoding="utf-8")
    with pytest.raises(sabot.ConfigError):
        sabot.load_config(str(bad))
    bad.write_text('[sabot]\nsuite = "x"\n[[mutation]]\nlabel = "y"\n',
                   encoding="utf-8")
    with pytest.raises(sabot.ConfigError):
        sabot.load_config(str(bad))


def test_the_cli_runs_the_example_end_to_end():
    """The README walkthrough must actually work -- this is what runs it."""
    import subprocess
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = subprocess.run(
        [sys.executable, os.path.join(here, "sabot.py"),
         os.path.join(here, "example", "sabot.toml")],
        capture_output=True, encoding="utf-8", errors="replace", timeout=120)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "canary correctly ignored" in out.stdout
    assert out.stdout.count("CAUGHT") >= 2
    assert "restored: suite GREEN" in out.stdout
