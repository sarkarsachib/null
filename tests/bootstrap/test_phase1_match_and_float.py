"""Regression tests for silent-wrong-answer defects in the self-hosted chain.

Each used to compile "successfully" and then do the wrong thing:

* ``match`` emitted no comparison and no branch. Every arm's body was emitted
  inline, so the first arm always ran (and control fell through the rest), on
  both the bootstrap VM and native code.
* A float literal lexed as ``3`` followed by ``.5``, which the parser read as a
  ``get_member`` access on field ``5``: ``let x = 3.5`` produced an integer 3 and
  a member lookup.

The tests assert both the IR the emitter must produce and the value the
generated x86-64 binary actually prints, so a lowering that only looks right in
the IR stream cannot pass.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

from null_system.lang.compiler import NullLangCompiler
from null_system.lang.modern.modern_rust import ModernRustParser
from null_system.vm.vm import NullVM

ROOT = Path(__file__).resolve().parents[2]

MATCH_PROGRAM = (
    "let x = 2\n"
    "match x {\n"
    '    1 => println("one"),\n'
    '    2 => println("two"),\n'
    '    _ => println("other")\n'
    "}\n"
)


def _emit_ir(tmp_path, monkeypatch, program: str) -> str:
    """Run the self-hosted emitter on a program and return its IR file."""
    stream = NullLangCompiler().compile(
        ModernRustParser().parse((ROOT / "bootstrap" / "emitter.null").read_text())
    )
    workdir = tmp_path / "emit"
    (workdir / "bootstrap").mkdir(parents=True)
    (workdir / "bootstrap" / "input.null").write_text(program)
    (workdir / "bootstrap" / "compile-only.flag").write_text("")
    monkeypatch.chdir(workdir)
    result = NullVM().execute(stream)
    assert result.success, result.error
    return (workdir / "bootstrap" / "program.ir").read_text()


def _run_backend(tmp_path, monkeypatch, ir_text: str):
    stream = NullLangCompiler().compile(
        ModernRustParser().parse((ROOT / "bootstrap" / "native.null").read_text())
    )
    workdir = tmp_path / "native"
    (workdir / "bootstrap").mkdir(parents=True)
    (workdir / "bootstrap" / "program.ir").write_text(ir_text)
    monkeypatch.chdir(workdir)
    result = NullVM().execute(stream)
    assert result.success, result.error
    return workdir, result


def _build(workdir: Path, name: str) -> Path:
    if shutil.which("cc") is None:
        pytest.skip("cc is required to assemble the generated code")
    asm = workdir / "bootstrap" / "program.s"
    exe = workdir / name
    subprocess.run(["cc", "-o", str(exe), str(asm)], check=True)
    return exe


def _native_stdout_and_report(tmp_path, monkeypatch, program: str):
    ir = _emit_ir(tmp_path, monkeypatch, program)
    workdir, _ = _run_backend(tmp_path, monkeypatch, ir)
    report = (workdir / "bootstrap" / "backend.report").read_text()
    exe = _build(workdir, "prog")
    run = subprocess.run([str(exe)], capture_output=True, text=True)
    return run, report, ir


def test_match_emits_a_compare_and_branch_per_arm(tmp_path, monkeypatch):
    ir = _emit_ir(tmp_path, monkeypatch, MATCH_PROGRAM)

    # one EQ (22) guarding each literal arm, each followed by a conditional
    # branch (40) to the arm's label, and an unconditional jump (41) past the
    # rest of the chain at the end of the arm body.
    assert ir.count("IR\t22\t") == 2
    assert "IR\t40\tL_s1_a0\tcontrol" in ir
    assert "IR\t40\tL_s1_a1\tcontrol" in ir
    assert "IR\t41\tL_s1_end\tcontrol" in ir
    assert "LABEL\tL_s1_a0" in ir and "LABEL\tL_s1_a1" in ir
    # the old stream had a single catch-all row and no branch at all
    assert "IR\t52\tno_match\tmatch" not in ir
    assert "IR\t50\t" not in ir


def test_match_runs_only_the_matching_arm_natively(tmp_path, monkeypatch):
    run, report, _ = _native_stdout_and_report(tmp_path, monkeypatch, MATCH_PROGRAM)

    assert "FALLBACK" not in report
    assert run.returncode == 0
    assert run.stdout.strip() == "two"


def test_match_falls_through_to_the_wildcard_arm(tmp_path, monkeypatch):
    program = MATCH_PROGRAM.replace("let x = 2", "let x = 9")
    run, report, _ = _native_stdout_and_report(tmp_path, monkeypatch, program)

    assert "FALLBACK" not in report
    assert run.returncode == 0
    assert run.stdout.strip() == "other"


def test_match_compares_string_patterns(tmp_path, monkeypatch):
    program = (
        'let s = "b"\n'
        "match s {\n"
        '    "a" => println("A"),\n'
        '    "b" => println("B"),\n'
        '    _ => println("Z")\n'
        "}\n"
    )
    run, report, _ = _native_stdout_and_report(tmp_path, monkeypatch, program)

    assert "FALLBACK" not in report
    assert run.returncode == 0
    assert run.stdout.strip() == "B"


def test_float_literal_is_a_single_tagged_constant(tmp_path, monkeypatch):
    ir = _emit_ir(tmp_path, monkeypatch, "let x = 3.5\n")

    assert "IR\t1\t3.5\tscalar\tfloat" in ir
    # the defect: `3.5` used to become the integer 3 plus a member access
    assert "get_member" not in ir
    assert "IR\t1\t3\tscalar" not in ir


def test_float_literal_prints_its_fractional_value(tmp_path, monkeypatch):
    run, report, _ = _native_stdout_and_report(
        tmp_path, monkeypatch, "let x = 3.5\nprintln(x)\n"
    )

    assert "FALLBACK" not in report
    assert run.returncode == 0
    assert run.stdout.strip() == "3.5"


def test_negative_and_wide_float_literals_survive(tmp_path, monkeypatch):
    program = "let a = 0.5\nlet b = 12.25\nlet c = 100.0\nprintln(a)\nprintln(b)\nprintln(c)\n"
    run, report, _ = _native_stdout_and_report(tmp_path, monkeypatch, program)

    assert "FALLBACK" not in report
    assert run.returncode == 0
    assert run.stdout.split() == ["0.5", "12.25", "100"]


def test_float_addition_lowers_to_sse2(tmp_path, monkeypatch):
    # The value is a raw double in the frame slot, so `+` must go through
    # addsd. Integer add on those bits would print a plausible wrong number.
    program = "let a = 1.5\nlet b = a + 1.0\nprintln(b)\n"
    run, report, ir = _native_stdout_and_report(tmp_path, monkeypatch, program)

    assert "IR\t10\t" in ir
    assert "FALLBACK" not in report
    assert "LOWERED 10 float-add" in report
    assert run.returncode == 0
    assert run.stdout.strip() == "2.5"


def test_float_subtraction_lowers_to_sse2(tmp_path, monkeypatch):
    program = "let a = 7.5\nlet b = a - 0.5\nprintln(b)\n"
    run, report, _ = _native_stdout_and_report(tmp_path, monkeypatch, program)

    assert "FALLBACK" not in report
    assert "LOWERED 11 float-sub" in report
    assert run.returncode == 0
    assert run.stdout.strip() == "7"


def test_float_multiplication_lowers_to_sse2(tmp_path, monkeypatch):
    program = "let a = 3.0\nlet b = a * 2.5\nprintln(b)\n"
    run, report, _ = _native_stdout_and_report(tmp_path, monkeypatch, program)

    assert "FALLBACK" not in report
    assert "LOWERED 12 float-mul" in report
    assert run.returncode == 0
    assert run.stdout.strip() == "7.5"


def test_float_division_lowers_to_sse2(tmp_path, monkeypatch):
    program = "let a = 5.0\nlet b = a / 2.0\nprintln(b)\n"
    run, report, _ = _native_stdout_and_report(tmp_path, monkeypatch, program)

    assert "FALLBACK" not in report
    assert "LOWERED 13 float-div" in report
    assert run.returncode == 0
    assert run.stdout.strip() == "2.5"


def test_float_arithmetic_accepts_an_integer_operand(tmp_path, monkeypatch):
    program = "let a = 1.5\nlet b = a + 2\nprintln(b)\n"
    run, report, _ = _native_stdout_and_report(tmp_path, monkeypatch, program)

    assert "FALLBACK" not in report
    assert "LOWERED 10 float-add" in report
    assert run.returncode == 0
    assert run.stdout.strip() == "3.5"


def test_float_division_by_zero_traps(tmp_path, monkeypatch):
    # The VM raises on a zero divisor, so the native path must too, not print inf.
    program = "let a = 1.0\nlet b = 0.0\nlet c = a / b\nprintln(c)\n"
    run, report, _ = _native_stdout_and_report(tmp_path, monkeypatch, program)

    assert "FALLBACK" not in report
    assert run.returncode == 5


def test_variant_pattern_traps_instead_of_running_the_first_arm(tmp_path, monkeypatch):
    # `Ok(value)` needs a tagged union to destructure; without one the only
    # honest lowering is an explicit trap, never a silent fall-through.
    program = (
        "let total = 3\n"
        "match total {\n"
        "    Ok(value) => println(value),\n"
        '    _ => println("none")\n'
        "}\n"
    )
    ir = _emit_ir(tmp_path, monkeypatch, program)
    assert "IR\t52\tOk(bind value)\tmatch" in ir

    workdir, _ = _run_backend(tmp_path, monkeypatch, ir)
    report = (workdir / "bootstrap" / "backend.report").read_text()
    assert "FALLBACK 52" in report
    exe = _build(workdir, "variant")
    run = subprocess.run([str(exe)], capture_output=True, text=True)
    assert run.returncode == 4

_IR_RUNS = [0]


def _run_ir(tmp_path, monkeypatch, ir_text: str):
    """Lower hand-written IR with the self-hosted backend and run the binary.

    Each call gets its own directory: a test compares several opcodes in a row
    and the backend always writes bootstrap/program.s.
    """
    _IR_RUNS[0] = _IR_RUNS[0] + 1
    workdir = tmp_path / ("ir" + str(_IR_RUNS[0]))
    (workdir / "bootstrap").mkdir(parents=True)
    stream = NullLangCompiler().compile(
        ModernRustParser().parse((ROOT / "bootstrap" / "native.null").read_text())
    )
    (workdir / "bootstrap" / "program.ir").write_text(ir_text)
    monkeypatch.chdir(workdir)
    result = NullVM().execute(stream)
    assert result.success, result.error
    report = (workdir / "bootstrap" / "backend.report").read_text()
    exe = _build(workdir, "prog")
    run = subprocess.run([str(exe)], capture_output=True, text=True)
    return run, report


def _float_const_ir(value: str) -> str:
    return "IR\t1\t" + value + "\tscalar\tfloat\n"


def _compare_ir(left: str, right: str, op: int) -> str:
    return (
        _float_const_ir(left)
        + _float_const_ir(right)
        + "IR\t" + str(op) + "\t\tscalar\n"
        + "IR\t30\t\tscalar\n"
        + "IR\t255\tHALT\tscalar\tend\n"
    )


def test_float_ordering_compares_values_not_raw_bits(tmp_path, monkeypatch):
    # The defect: ordering was a raw `cmp` on the double bit patterns, which
    # ignores the sign-magnitude layout, so negative values ordered wrongly:
    # (0.0 - 1.5) < (0.0 - 2.5) used to print true.
    program = (
        "let a = 0.0 - 1.5\n"
        "let b = 0.0 - 2.5\n"
        "println(a < b)\n"
        "println(b < a)\n"
        "println(a > b)\n"
        "println(a >= b)\n"
        "println(a <= b)\n"
    )
    run, report, _ = _native_stdout_and_report(tmp_path, monkeypatch, program)

    assert "FALLBACK" not in report
    assert "LOWERED 11 float-sub" in report
    assert "LOWERED 21 float-lt" in report
    assert "LOWERED 20 float-gt" in report
    assert "LOWERED 24 float-ge" in report
    assert "LOWERED 25 float-le" in report
    assert run.returncode == 0
    assert run.stdout.split() == ["false", "true", "true", "true", "false"]


def test_float_ordering_accepts_an_integer_operand(tmp_path, monkeypatch):
    program = (
        "let a = 1.5\n"
        "println(a < 1)\n"
        "println(a <= 2)\n"
        "println(a > 2)\n"
        "println(a >= 1.5)\n"
    )
    run, report, _ = _native_stdout_and_report(tmp_path, monkeypatch, program)

    assert "FALLBACK" not in report
    assert run.returncode == 0
    assert run.stdout.split() == ["false", "true", "false", "true"]


def test_float_equality_compares_values_not_raw_bits(tmp_path, monkeypatch):
    program = (
        "let a = 1.5 + 0.5\n"
        "println(a == 2.0)\n"
        "println(a != 2.0)\n"
        "println(a == 3.0)\n"
        "println(a != 3.0)\n"
    )
    run, report, _ = _native_stdout_and_report(tmp_path, monkeypatch, program)

    assert "FALLBACK" not in report
    assert "LOWERED 22 float-eq" in report
    assert "LOWERED 23 float-ne" in report
    assert run.returncode == 0
    assert run.stdout.split() == ["true", "false", "false", "true"]


def test_float_ordering_inside_a_branch_does_not_use_a_raw_compare(tmp_path, monkeypatch):
    # `fast_pattern` fuses LOAD/LOAD/compare/BRANCH into `cmp` + inverse jump.
    # A float operand must not take that path, or the branch orders the bits.
    program = (
        "let a = 0.0 - 2.5\n"
        "if a < 0.0 {\n"
        '    println("negative")\n'
        "}\n"
        "if a < 0.0 - 5.0 {\n"
        '    println("too low")\n'
        "}\n"
    )
    run, report, _ = _native_stdout_and_report(tmp_path, monkeypatch, program)

    assert "FALLBACK" not in report
    assert run.returncode == 0
    assert run.stdout.strip() == "negative"


def test_float_signed_zero_is_equal_and_unordered(tmp_path, monkeypatch):
    # The front end has no signed-zero literal (a leading `-` is an integer
    # negation), so this drives the backend directly with the two bit patterns.
    run, report = _run_ir(tmp_path, monkeypatch, _compare_ir("-0.0", "0.0", 22))
    assert "FALLBACK" not in report
    assert run.returncode == 0
    assert run.stdout.strip() == "true"

    run, _ = _run_ir(tmp_path, monkeypatch, _compare_ir("-0.0", "0.0", 21))
    assert run.stdout.strip() == "false"

    run, _ = _run_ir(tmp_path, monkeypatch, _compare_ir("-0.0", "0.0", 25))
    assert run.stdout.strip() == "true"

    run, _ = _run_ir(tmp_path, monkeypatch, _compare_ir("-0.0", "0.0", 20))
    assert run.stdout.strip() == "false"


def test_float_nan_ordering_and_equality(tmp_path, monkeypatch):
    # Same reason as above: there is no NaN literal in the language, so a real
    # NaN bit pattern arrives as a float constant and every ordering/equality
    # comparison except `!=` must be false, as IEEE 754 requires.
    for op in (20, 21, 24, 25, 22):
        run, report = _run_ir(tmp_path, monkeypatch, _compare_ir("nan", "1.0", op))
        assert "FALLBACK" not in report
        assert run.returncode == 0
        assert run.stdout.strip() == "false", "opcode " + str(op)

    run, _ = _run_ir(tmp_path, monkeypatch, _compare_ir("nan", "1.0", 23))
    assert run.stdout.strip() == "true"

    run, _ = _run_ir(tmp_path, monkeypatch, _compare_ir("nan", "nan", 22))
    assert run.stdout.strip() == "false"


def _fast_add_float_ir(left: str, right: str) -> str:
    return (
        _float_const_ir(left)
        + _float_const_ir(right)
        + "IR\t101\t\tscalar\n"
        + "IR\t30\t\tscalar\n"
        + "IR\t255\tHALT\tscalar\tend\n"
    )


def test_fast_add_float_lowers_to_sse2(tmp_path, monkeypatch):
    # Opcode 101 was an explicit fallback (`null_unsupported`), even though the
    # checked opcode 10 path already added doubles. No front end emits 101 yet,
    # so the backend is driven with hand-written IR.
    run, report = _run_ir(tmp_path, monkeypatch, _fast_add_float_ir("1.5", "2.0"))

    assert "FALLBACK" not in report
    assert "LOWERED 101 fast-add-float" in report
    assert run.returncode == 0
    assert run.stdout.strip() == "3.5"


def test_fast_add_float_agrees_with_checked_float_add(tmp_path, monkeypatch):
    # Same operands, same result: 101 is the unchecked form of 10, not a
    # different arithmetic. `addsd` on the raw bits is what makes it work.
    left, right = "-2.5", "-0.125"
    checked = (
        _float_const_ir(left)
        + _float_const_ir(right)
        + "IR\t10\t\tscalar\n"
        + "IR\t30\t\tscalar\n"
        + "IR\t255\tHALT\tscalar\tend\n"
    )
    fast_run, fast_report = _run_ir(
        tmp_path, monkeypatch, _fast_add_float_ir(left, right)
    )
    checked_run, checked_report = _run_ir(tmp_path, monkeypatch, checked)

    assert "FALLBACK" not in fast_report
    assert "FALLBACK" not in checked_report
    assert "LOWERED 101 fast-add-float" in fast_report
    assert "LOWERED 10 float-add" in checked_report
    assert fast_run.returncode == 0
    assert fast_run.stdout.strip() == "-2.625"
    assert fast_run.stdout == checked_run.stdout


def test_fast_add_float_result_is_tagged_float(tmp_path, monkeypatch):
    # A float result must stay a float: printing it as an integer would show
    # the double's bit pattern. Adding 0.0 to 0.5 then printing proves the
    # destination slot kept the float tag.
    # A second FAST_ADD_FLOAT consumes the result only as a double if the
    # destination slot kept the `float` tag; an int tag would make
    # cvtsi2sd read the bit pattern as a huge integer instead.
    ir = (
        _float_const_ir("0.5")
        + _float_const_ir("0.0")
        + "IR\t101\t\tscalar\n"
        + _float_const_ir("1.0")
        + "IR\t101\t\tscalar\n"
        + "IR\t30\t\tscalar\n"
        + "IR\t255\tHALT\tscalar\tend\n"
    )
    run, report = _run_ir(tmp_path, monkeypatch, ir)

    assert "FALLBACK" not in report
    assert report.count("LOWERED 101 fast-add-float") == 2
    assert run.returncode == 0
    assert run.stdout.strip() == "1.5"


def test_fast_add_float_accepts_an_integer_operand(tmp_path, monkeypatch):
    # FAST_ADD_FLOAT converts a statically integer operand with cvtsi2sd, just
    # as opcode 10 does; that is a compile-time type, not a runtime tag check.
    ir = (
        _float_const_ir("1.5")
        + "IR\t1\t2\tscalar\n"
        + "IR\t101\t\tscalar\n"
        + "IR\t30\t\tscalar\n"
        + "IR\t255\tHALT\tscalar\tend\n"
    )
    run, report = _run_ir(tmp_path, monkeypatch, ir)

    assert "FALLBACK" not in report
    assert "LOWERED 101 fast-add-float" in report
    assert run.returncode == 0
    assert run.stdout.strip() == "3.5"


def _neg_ir(value: str) -> str:
    return (
        _float_const_ir(value)
        + "IR\t70\tneg\tscalar\tarity=1\n"
        + "IR\t30\t\tscalar\n"
        + "IR\t255\tHALT\tscalar\tend\n"
    )


def test_float_negation_flips_the_sign_bit(tmp_path, monkeypatch):
    # The defect: `neg` was an integer two's-complement negation of the raw
    # double bits. 0.5 is 0x3FE0000000000000 and integer-negating it yields
    # 0xC020000000000000, which prints as -8.
    run, report, ir = _native_stdout_and_report(
        tmp_path, monkeypatch, "let a = -0.5\nprintln(a)\n"
    )

    assert "IR\t70\tneg\tscalar" in ir
    assert "FALLBACK" not in report
    assert "LOWERED 70 neg-float" in report
    assert run.returncode == 0
    assert run.stdout.strip() == "-0.5"


def test_double_float_negation_round_trips(tmp_path, monkeypatch):
    program = "let a = -2.5\nlet b = -a\nprintln(b)\nprintln(a)\n"
    run, report, _ = _native_stdout_and_report(tmp_path, monkeypatch, program)

    assert "FALLBACK" not in report
    assert run.returncode == 0
    assert run.stdout.split() == ["2.5", "-2.5"]


def test_integer_negation_is_still_an_integer_neg(tmp_path, monkeypatch):
    # The float path must not take over the integer one.
    run, report, _ = _native_stdout_and_report(
        tmp_path, monkeypatch, "let a = -7\nprintln(a)\n"
    )

    lines = report.splitlines()
    assert "FALLBACK" not in report
    assert "LOWERED 70 neg" in lines
    assert "LOWERED 70 neg-float" not in lines
    assert run.returncode == 0
    assert run.stdout.strip() == "-7"


def test_float_negation_is_exact_for_infinities(tmp_path, monkeypatch):
    # No source literal spells an infinity, so drive the backend with IR. A
    # sign flip leaves inf/-inf as exact bit patterns; an integer `neg` would
    # not.
    ir = (
        _float_const_ir("inf")
        + "IR\t70\tneg\tscalar\tarity=1\n"
        + _float_const_ir("-inf")
        + "IR\t22\t\tscalar\n"
        + "IR\t30\t\tscalar\n"
        + "IR\t255\tHALT\tscalar\tend\n"
    )
    run, report = _run_ir(tmp_path, monkeypatch, ir)

    assert "FALLBACK" not in report
    assert "LOWERED 70 neg-float" in report
    assert run.returncode == 0
    assert run.stdout.strip() == "true"


def test_float_negation_of_zero_sets_the_sign_bit(tmp_path, monkeypatch):
    # -0.0 == 0.0, so equality cannot catch a lost sign bit; the printed sign
    # is what proves the flip happened.
    run, report = _run_ir(tmp_path, monkeypatch, _neg_ir("0.0"))
    assert "FALLBACK" not in report
    assert "LOWERED 70 neg-float" in report
    assert run.returncode == 0
    assert run.stdout.strip().startswith("-")
    assert run.stdout.strip().lstrip("-").strip("0.") == ""

    ir = (
        _float_const_ir("0.0")
        + "IR\t70\tneg\tscalar\tarity=1\n"
        + _float_const_ir("-0.0")
        + "IR\t22\t\tscalar\n"
        + "IR\t30\t\tscalar\n"
        + "IR\t255\tHALT\tscalar\tend\n"
    )
    run, _ = _run_ir(tmp_path, monkeypatch, ir)
    assert run.stdout.strip() == "true"


def test_string_variable_concat_lowers_to_the_string_runtime(tmp_path, monkeypatch):
    # The defect: `fast_partial` fused LOAD/LOAD/ADD into a bare integer `add`,
    # so two string variables printed a pointer sum instead of the joined text.
    program = 'let a = "x"\nlet b = "y"\nprintln(a + b)\n'
    run, report, _ = _native_stdout_and_report(tmp_path, monkeypatch, program)

    assert "FALLBACK" not in report
    assert "LOWERED 10 str-concat" in report
    # the fused integer add is exactly what must not happen here
    assert "LOWERED reg-partial" not in report
    assert run.returncode == 0
    assert run.stdout.strip() == "xy"


def test_string_variable_concat_result_can_be_stored(tmp_path, monkeypatch):
    # A concat that feeds a variable must still pick the string lowering; the
    # destination slot holds the tagged pointer the runtime returned.
    program = 'let a = "x"\nlet b = "y"\nlet c = a + b\nprintln(c)\n'
    run, report, _ = _native_stdout_and_report(tmp_path, monkeypatch, program)

    assert "FALLBACK" not in report
    assert "LOWERED 10 str-concat" in report
    assert run.returncode == 0
    assert run.stdout.strip() == "xy"


def test_mixed_string_and_integer_concat_uses_the_dynamic_add(tmp_path, monkeypatch):
    # Opcode 10 only had a lowering for a string/string pair, so one string and
    # one integer operand took the integer add and printed nothing (the pointer
    # plus 2 was not a string). The mixed pair must reach null_dyn_add, which
    # converts the integer and concatenates.
    program = 'let a = "n="\nlet b = 2\nprintln(a + b)\n'
    run, report, _ = _native_stdout_and_report(tmp_path, monkeypatch, program)

    assert "FALLBACK" not in report
    assert "LOWERED 10 dyn-add" in report
    assert "LOWERED 10 str-concat" not in report
    assert run.returncode == 0
    assert run.stdout.strip() == "n=2"


def test_integer_first_mixed_concat_uses_the_dynamic_add(tmp_path, monkeypatch):
    # The operand order must not matter: null_dyn_add converts whichever side is
    # an integer. This keeps the two string arms from depending on one layout.
    program = 'let a = 2\nlet b = " items"\nprintln(a + b)\n'
    run, report, _ = _native_stdout_and_report(tmp_path, monkeypatch, program)

    assert "FALLBACK" not in report
    assert "LOWERED 10 dyn-add" in report
    assert run.returncode == 0
    assert run.stdout.strip() == "2 items"


def test_integer_variable_add_still_fuses(tmp_path, monkeypatch):
    # The string guard must not cost the integer fast path its register fusion.
    program = "let a = 2\nlet b = 3\nprintln(a + b)\n"
    run, report, _ = _native_stdout_and_report(tmp_path, monkeypatch, program)

    assert "FALLBACK" not in report
    assert "LOWERED reg-partial" in report
    assert "LOWERED 10 str-concat" not in report
    assert run.returncode == 0
    assert run.stdout.strip() == "5"


def test_float_first_mixed_concat_converts_the_float(tmp_path, monkeypatch):
    # A float and a string: the SSE2 arm would cvtsi2sd the tagged string
    # pointer and print an ASLR-dependent double. The float operand has to be
    # converted on the dynamic-add path, then concatenated as text.
    program = 'let a = 1.5\nlet b = "x"\nprintln(a + b)\n'
    run, report, _ = _native_stdout_and_report(tmp_path, monkeypatch, program)

    assert "FALLBACK" not in report
    assert "LOWERED 10 dyn-add" in report
    assert "float-add" not in report
    assert run.returncode == 0
    assert run.stdout.strip() == "1.5x"


def test_string_first_mixed_float_concat_converts_the_float(tmp_path, monkeypatch):
    # Operand order must not matter: whichever slot holds the float is the one
    # converted to text before null_dyn_add sees the pair.
    program = 'let a = "x"\nlet b = 1.5\nprintln(a + b)\n'
    run, report, _ = _native_stdout_and_report(tmp_path, monkeypatch, program)

    assert "FALLBACK" not in report
    assert "LOWERED 10 dyn-add" in report
    assert "float-add" not in report
    assert run.returncode == 0
    assert run.stdout.strip() == "x1.5"
