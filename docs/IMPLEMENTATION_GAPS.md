# Implementation Gaps — Prioritized

Every item below was reproduced in this session unless marked otherwise. Each has
a reproduction, the root cause with a file reference, and the scope of the fix.

Priority: **P0** = produces wrong results or blocks a phase; **P1** = missing
capability the roadmap requires; **P2** = unverified or dead code.

## Resolved in Phase 1 (2026-11-28)

These were reproduced, fixed in `bootstrap/`, and are now covered by tests. The
original analysis is kept below because the reproductions still describe the
failure modes.

| Item | Defect | Fix | Test |
| --- | --- | --- | --- |
| P0-1 | `match` emitted no compare and no branch | `emit_match`: hidden subject slot, `EQ` + `JUMP_IF_FALSE` per literal arm | `test_phase1_match_and_float.py`, conformance corpus |
| P0-2 | `3.5` lexed as `3` + `get_member field=5` | `scan_number` takes a fractional part only when a digit follows the dot; float constants load from `.double` rodata | same |
| P0-5 | nothing compared the VM against native output | `test_semantic_conformance.py`: 18 programs, VM vs native vs specified stdout | that file |
| P0-6 | an array of strings lost its element type after index 0 (`words[1]` printed as a tagged pointer, `LEN(words[1])` garbage, then SIGSEGV) | the array-literal element spec was built from `types` while the store loop shrank it; it is now built first | conformance `array-of-strings` |
| P0-7 | `7 / 2` printed `3.5` on the VM and `3` natively | VM division now truncates toward zero with a doubling long-division helper, matching `idiv` | conformance `integer-division-*` |
| P1-7 | `SPLIT`, `JOIN`, `SUBSTR`, `SLICE`, `CONTAINS`, `TO_STRING`, `TO_NUMBER`, `WRITE_FILE`, `FILE_EXISTS` were unknown calls on the bootstrap VM while the native runtime implemented them | implemented in `bootstrap/vm.null` | conformance `string-*`, `integer-division-*` |
| P0-8 | a syntax error became `IR 255 unsupported:…`, a silent no-op in both backends (exit 0, truncated program) | emitter reports `ERROR: unsupported construct …`; VM stops; native routes to `null_unsupported` (exit 4) | `test_diagnostics.py` |

## Resolved in Phase 2 (2026-11-28)

Both defects were in the Python toolchain, not the bootstrap front end. They are
fixed and covered by `tests/test_compiler.py::TestEmitterOpcodes` and
`TestOptimizationPasses`; the analysis below is kept for the failure modes.

| Item | Defect | Fix | Test |
| --- | --- | --- | --- |
| P0-3 | `AST_TO_SUPERBIT_TABLE` held bare strings, so `to_bytes()` raised `ValueError: invalid literal for int() … 'BINARY_ADD'` | table values are `SuperBitOpCode` members | `TestEmitterOpcodes` asserts both emitted opcodes and the serialized bytes |
| P0-4 | `DeduplicationPass` / `CompressionPass` read the removed `symbol` / `bits` API | both passes use `opcode` / `operand`; `_FOLDABLE_OPS` decides what may be folded | `TestOptimizationPasses` |

After the fixes: `pytest tests/test_compiler.py` → 13 passed,
`pytest tests/test_integration.py` → 17 passed.

## Resolved in Phase 3 (2026-11-30)

| Item | Defect | Fix | Test |
| --- | --- | --- | --- |
| P0-10 | `a + b` on two string variables was fused into an integer `add` on the tagged pointers, printing a pointer sum instead of the joined text | `fast_partial` / `fast_pattern` refuse a window with a `str` variable operand, so opcode 10 reaches the string arm | `test_phase1_match_and_float.py` |
| P0-11 | `a + b` with one string and one integer operand took the integer `add`, printed an empty line and reported no `LOWERED` row | opcode 10 routes a mixed string operand pair to `null_dyn_add`, which converts the integer and concatenates | `test_phase1_match_and_float.py` |
| P0-12 | `a + b` with one float and one string operand took the SSE2 float arm, converted the tagged string pointer to a double and printed an ASLR-dependent number | opcode 10 detects a float/string pair, converts the float slot with `null_float_to_str`, then calls `null_dyn_add` | `test_phase1_match_and_float.py` |

### P0-10 — register fusion bypassed the string concat arm

**Reproduction**

```null
let a = "x";
let b = "y";
println(a + b);
```

Before the fix this compiled with `FALLBACK 0` and printed
`-9223182230935223806` — the integer sum of the two tagged pointers — on the
native backend. No error was reported: the wrong answer arrived through a
lowering that called itself successful.

**Root cause** — not the type stack. `fast_partial` in `bootstrap/native.null`
matched `LOAD a` / `LOAD b` / `ADD` and emitted a bare `add rax, r12`, reporting
`LOWERED reg-partial`. That window is sound only for integers, and it ran before
the opcode-10 arm could look at the operand types, so the string branch calling
`null_dyn_add` / `null_str_concat` was never reached. A `LOWERED reg-partial`
row in the report is the evidence that fusion happened.

**Fix** — `is_str_var(name, var_types, slot_names)`, called from guards in both
fusion helpers: `fast_partial` refuses when either operand register belongs to a
`str` variable, and `fast_pattern` refuses the operator or either operand. The
window then falls through to the opcode-10 path. The integer fast path keeps
fusing: `2 + 3` still reports `LOWERED reg-partial`.

**Verified** — `LOWERED 10 str-concat` with no `reg-partial`, printing `xy`;
storing the result in a third variable also prints `xy`; two integer variables
still print `5`.

**Follow-up** — the mixed `str + int` case was a separate gap and is fixed as
P0-11 below; it was not caused by the fusion guard.

### P0-11 — opcode 10 had no arm for a mixed string/integer operand pair

**Reproduction**

```null
let a = "n=";
let b = 2;
println(a + b);
```

Before the fix this compiled with `FALLBACK 0`, emitted no `LOWERED` row for the
add, and printed a single empty line.

**Root cause** — the opcode-10 arm in `bootstrap/native.null` only recognised
three cases: an `any` operand (`add_any`, dynamic add), a `str`/`str` pair
(`add_str`, `null_str_concat`), and everything else as an integer add. A
`str`/`int` pair matched only the last case, so the tagged string pointer plus 2
was treated as a number and the next print read it as a non-string.

**Fix** — after the string-pair test, a second check sets `add_any` when either
top operand is `str`. That routes the mixed pair to `null_dyn_add`, which tests
the 2-bit tag on each side, converts the integer with `null_int_to_str` and calls
`null_str_concat`. It reports `LOWERED 10 dyn-add` and leaves the slot `any`. A
float operand still takes the SSE2 arm first, and a `str`/`str` pair still takes
the direct concat arm.

**Verified** — `"n=" + 2` prints `n=2` with `LOWERED 10 dyn-add`; `2 + " items"`
prints `2 items`, so operand order does not matter; two string variables still
report `LOWERED 10 str-concat`; two integer variables still fuse to
`LOWERED reg-partial` and print the sum.

### P0-12 — opcode 10 sent a float/string pair through the SSE2 arm

**Reproduction**

```null
let a = 1.5;
let b = "x";
println(a + b);
```

Before the fix this compiled with `FALLBACK 0` and reported
`LOWERED 10 float-add`. The generated code ran `cvtsi2sd` on the tagged string
pointer, so the printed value was a pointer-derived double
(`4611780705135841280`) that changed between runs as ASLR moved the string. The
same happened for `"x" + 1.5`: the string sat in the low slot and was still
loaded as an integer.

**Root cause** — `has_float` was checked before any string test in the opcode-10
arm, so one float operand claimed the pair for the SSE2 sequence regardless of
what the other operand held. The float slot holds raw double bits with no runtime
tag (tags are 0 int, 1 str, 2 ptr), so `null_dyn_add` cannot recognise a float at
run time; the decision has to be made in the backend while the type stack still
knows the operand is `float`.

**Fix** — a new `has_str` helper mirrors `has_float`, and the opcode-10 arm tests
both: a float/string pair is taken out of the SSE2 path and handled by
`null_float_to_str`, which formats the double from the raw bits (the same six
fractional digits and trailing-zero trim as `null_print_f64`) into a `malloc`'d,
tagged string, then stored back in the float's slot with the stack type rewritten
to `str`. `null_dyn_add` then sees two tagged strings and concatenates. It
reports `LOWERED 10 dyn-add`. Float/float and pure integer pairs, and a float
with an integer, still take the SSE2 arm.

**Verified** — `1.5 + "x"` prints `1.5x` and `"x" + 1.5` prints `x1.5`, both with
`LOWERED 10 dyn-add` and no `float-add` row, through the native driver and through
the rebuilt seed; the string is not ASLR-dependent any more. String/string and
string/integer pairs keep their previous lowerings.

---

## P0-1 — `match` emits no branch, in both backends

**Reproduction**

```null
let n = 2;
match n {
    1 => { println("one"); }
    2 => { println("two"); }
}
```

Native: prints `one`. Python VM: prints `one` **and** `two`.

**Emitted IR** (`bootstrap/emitter.null`):

```
IR  1  2  scalar
IR  3  n  scalar
IR  2  n  scalar
IR 50  NUM 1  match
IR  1  one  scalar  str
IR 30  ""   scalar
IR 41  L_s1_end  control
LABEL L_s1_a0
IR 50  NUM 2  match
IR  1  two  scalar  str
IR 30  ""   scalar
IR 41  L_s1_end  control
LABEL L_s1_a1
IR 52  no_match  match
LABEL L_s1_end
```

There is no `COMPARE_EQ` between the subject and the pattern, and no
`JUMP_IF_FALSE` to `L_s1_aN`. `MATCH_TAG` (50) is emitted as a marker only. The
`JUMP` (41) to `L_s1_end` after each arm is unconditional, so arm 0 always runs
and its label is never a jump target.

**Root cause** — the `match` arm handler in `bootstrap/emitter.null` emits the
pattern and the body but not the test. `IR 52 MATCH_PATTERN` exists in
`bootstrap/ir.null` and is emitted as the fallthrough, but nothing consumes it.

**Scope** — one emitter change plus backend lowering for `MATCH_TAG`/`MATCH_PATTERN`.
Not a grammar change. Must be fixed before any `match` test is written, because
current tests would encode wrong behavior.

---

## P0-2 — Float literals were split by the number scanner (fixed)

**Original failure**

```null
let x = 3.5;
println(x);
```

```
--- backend.report ---
STAT reg x -> r12
FALLBACK 70 unknown-call-get_member
--- IR ---
IR   1  3   scalar
IR  70  get_member  scalar  field=5
IR   3  x   scalar
...
--- RUN ---
UNSUPPORTED OP!!   exit=4
```

**Original cause** — `scan_number` consumed digits only, so `3.5` became the
integer `3` followed by `.5`, which the emitter read as member access
`get_member field=5`.

**State now** — the scanner takes a fractional part at a `.` that is directly
followed by a digit, which leaves `..` (range) and `1.foo` (member access)
intact. Three copies exist because the front end is inlined per build:

| Module | Role | Float scanning |
| --- | --- | --- |
| `bootstrap/emitter.null` | lexer + parser + IR, the copy both drivers link | yes |
| `bootstrap/lexer.null` | standalone stage module, test/doc only | yes |
| `bootstrap/parser.null` | standalone stage module, test/doc only | yes |

Neither `bootstrap/link.null` nor `bootstrap/link_driver.null` includes the two
standalone modules, so changing them does not require a relink or a seed
rebuild; `emitter.null` is the copy that reaches generated code.

**Verified**

```
$ ./bootstrap/nulldriver-seed /tmp/f.null /tmp/f
LOWERED 0 FALLBACK 0
built /tmp/f
$ /tmp/f
3.5
```

IR is `IR 1 3.5 scalar float`, and the constant loads from `.double` rodata.
Tests: `tests/bootstrap/test_self_hosted_lexer.py` (float token plus the `..` and
member-access guards), `tests/bootstrap/test_self_hosted_parser.py` (`NUM 3.5`),
`tests/bootstrap/test_phase1_match_and_float.py` (backend lowering of float
literals).

---

## P0-3 — `AST_TO_SUPERBIT_TABLE` stores strings where opcodes are required

**Reproduction**

```
$ pytest tests/test_integration.py::TestIntegration::test_simple_arithmetic
src/null_system/superbit/ir.py:94: in to_bytes
    return bytes([int(self.opcode)]) + payload
E   ValueError: invalid literal for int() with base 10: 'BINARY_ADD'
```

**Root cause** — `src/null_system/superbit/emitter.py` maps AST node types to
bare strings (`"BINARY_ADD"`, `"COMPARE_GT"`) rather than `SuperBitOpCode`
members. `SuperBitIRToken.to_bytes()` coerces with `int()`, which fails.

**Blast radius** — 9 failures in `tests/test_integration.py`, 3 in
`tests/test_compiler.py`, plus `tests/test_compression.py` (2). Every
compile-to-binary path in the Python toolchain.

**Scope** — small and localized. Change the table values to enum members. Then
verify `binary/generator.py:102` → `superbit_stream.to_bytes()` succeeds.

---

## P0-4 — The optimizer uses a removed token API

**Reproduction** — `pytest tests/test_compiler.py::TestOptimizationPasses`:

```
AttributeError: 'SuperBitIRToken' object has no attribute 'symbol'
```

**Root cause** — `src/null_system/compiler/optimization.py` `DeduplicationPass`
and `CompressionPass` read `token.symbol` and `token.bits`. The token class now
exposes `opcode` and `operand`. `CompressionPass` also handles `//` (integer
division) with no matching opcode.

**Blast radius** — 3 failures in `tests/test_compiler.py`, 2 in
`tests/test_compression.py`, and the `test_optimization_passes` /
`test_constant_folding` failures in `test_integration.py`.

**Scope** — small. Update the two passes to the current token API.

---

## P0-5 — VM and native backend disagree on observable behavior

**Reproduction** — the same two programs from P0-1 and P0-2:

| Program | Python VM | Native |
| --- | --- | --- |
| `let x = 3.5; println(x);` | `3.5` | `UNSUPPORTED OP!!`, exit 4 |
| `match 2 {1=>"one" 2=>"two"}` | `one`, `two` | `one` |

**Root cause** — two independent implementations of the same IR semantics with
no differential test. Nothing in the repo compares their outputs.

**Scope** — this is the defect that makes every other test untrustworthy. The fix
is a harness: for each program in a corpus, run on both backends and require
identical stdout and exit code. That harness is the Phase 2 deliverable.

---

## P1-1 — Maps and object literals do not work

**Reproduction**

```null
let m = { "k": 1 };
```

Python: `SyntaxError: Unexpected input: Unexpected token Token('LBRACE', '{')`.
Native: `FALLBACK 1` → `UNSUPPORTED OP!!`.

**Root cause** — no map type in the runtime and no `LBRACE` object rule in
`modern_rust.lark`. Note `bootstrap/dual_modern.null` uses
`{ name: "null", version: 2 }` and the emitter produces `IR 70 object arity=2`,
but `object` has no backend lowering, so the fixture's IR is not executable.

**Scope** — a new runtime type. This is a design decision (hash map vs ordered
map, key types, literal syntax) before it is a coding task.

---

## P1-2 — No memory reclamation

**Measured** in `bootstrap/native.null`:

- `malloc@PLT` / `calloc@PLT`: 9 sites
- `realloc@PLT`: 2 sites
- `free@PLT`: **0**
- `mmap`: **0**
- GC: none

Every string concat, array grow, and slice allocates and never frees. The
`array_map` benchmark's 127 MB RSS against 2,184 KiB for `sum_loop`
(`bench/results/latest.md`) is consistent with this.

**Scope** — Phase 3. Needs a strategy decision (arena, refcount, tracing GC)
before code. `own`/`borrow`/`move`/`ref` are already lexed, so ownership-based
reclamation is the option the syntax already anticipates.

---

## P1-3 — The standard library is not written in Null

**Measured** — `src/null_system/stdlib/` contains exactly two files.

`math.null`:

```null
DEFINE sum WITH arr
    SET total TO 0
    SET len TO array.LENGTH(arr)
    REPEAT len TIMES
        SET i TO total                    # loop counter overwritten by the accumulator
        SET val TO array.SLICE(arr, total, 1)
        SET total TO math.ADD(i, val)
    END REPEAT
    RETURN total
END DEFINE
```

`SET i TO total` assigns the accumulator to the loop variable, and `i` is then
never used as an index. The function does not compute a sum. `min_in_array` and
`max_in_array` have the same pattern.

`strings.null` states in its own header: *"Currently, most implementations are in
Python stdlib. This file demonstrates the module structure."*

The real standard library is `src/null_system/lib/` — 12 Python modules, 1,328
LOC: `array_ops, io_ops, kg_ops, math_ops, ml_ops, nlp_ops, object_ops,
option_ops, registry, result_ops, text_ops`.

**Scope** — Phase 5. Each `lib/*.py` needs a Null equivalent. Blocked on P0-1
because a stdlib written in Null will use `match`.

---

## P1-4 — Ownership is lexed but never checked

**Measured** — `own`, `borrow`, `borrow_mut`, `move`, `ref` are in
`bootstrap/lexer.null`'s keyword table. `bootstrap/features_modern.null` uses
`fn apply(own value: Num) -> Num { let borrowed = &value; return borrowed * 2; }`.
The emitter emits `IR 3 borrowed` and `IR 2 borrowed` — a plain store and load.
No analysis runs.

**Scope** — Phase 3, and it should be decided together with P1-2, because
ownership is the reclamation strategy the syntax implies.

---

## P1-5 — The CLI is not a language toolchain

**Measured** — `src/null_system/cli.py` commands: `show-subsystems, observe,
compile, run, lsp, visualize, info, tokenize, translate, codegen, init, query,
reason, link-external, metrics`.

Absent: `build`, `test`, `fmt`, `clean`, `add`, `doc`, `bench`. Also absent: any
way to invoke the native backend. `bench/stage_runner.py` (Python) is the only
way to run a `.null` stage.

**Scope** — Phase 6. Depends on Phase 4 (a native driver binary).

---

## P1-8 — Diagnostics have no source location (fixed)

**Was** — a program with `let y = ;` reported
`ERROR: unsupported construct: unsupported:eof:PUNCT:;` with no line number.

**Fix** — `tokenize` now returns `["TOKENS", tokens, positions, eof_position]`,
where `positions[i]` is the `line:col` of token `i` and the last field is the
position just past the end of input. The parser reaches tokens through
`token_at` / `token_len`, so the wrapper never leaks into token text and the
canonical IR is unchanged. `parse_primary` stamps the position onto `eof`
nodes, `emit_expr` appends it as `@line:col` to the unsupported marker, and
`report_compile_errors` prints `2:9: error: unsupported construct: …`.

**Verified** — `tests/bootstrap/test_diagnostics.py` covers both the location
of the offending token and a clean program (no diagnostics). The fixed point
was re-run after the change.

**Remaining** — positions are attached only to the `eof` fallback. Nodes for
constructs that parse but cannot be lowered still report without a location,
because the AST carries no span.

## P1-6 — Division by zero traps instead of reporting (fixed)

**Was** — a native program dividing by zero exited with SIGFPE (code 136) and no
output, while an out-of-bounds index printed `OOB PANIC!!!` and exited 3.

**Fix** — every integer `idiv` in `bootstrap/native.null` (binary op 13, `/` and
`%` in `emit_tree`, and the `mod` builtin) is now preceded by a divisor test that
branches to `null_panic_divzero` on zero. That stub writes
`DIVISION BY ZERO!!!\n` and exits 5, mirroring the OOB panic path. A
`redirect_divzero` pass keeps the branch targets correct.

**Verified** — `tests/bootstrap/test_native_backend.py::test_source_division_by_zero_reports_instead_of_trapping`
assembles and runs a program with a computed zero divisor and asserts exit 5,
empty stdout and the panic text on stderr.

---

## P2-1 — The TypeScript VM does not compile

`npx tsc --noEmit` → 97 errors across 7 files; 67 in `vm/null_vm.ts`
(`LayerKind`, `layerExecutionManager`, `pushLayer` undefined), 23 in
`vm/memory.ts`. 18,856 LOC unbuildable, including all of `v10/`, `ai/`,
`quantum/`, `distributed/` and `security/`.

**Scope** — a decision, not a repair: either fix the type errors or delete the
tree. It is not in the shipped path, so repairing it has no language benefit.

---

## P2-2 — `NullCallContext` signature drift breaks ML and KG

**Reproduction** — 11 errors: `TypeError: NullCallContext.__init__() missing 2
required positional arguments: 'registry' and 'io'`.

**Blast radius** — 7 errors in `tests/integration/test_null_ml_lang.py`, 4 in
`tests/integration/test_null_kg_lang.py`.

**Scope** — small. Either default the two parameters or update the call sites.

---

## P2-3 — `numpy.uint4` does not exist

**Reproduction** — `pytest tests/ml/test_quantization.py`:
`AttributeError: module 'numpy' has no attribute 'uint4'`.

**Root cause** — 4-bit quantization is implemented by referencing a dtype NumPy
does not provide.

**Scope** — small, but only worth fixing if ML ships. See
[`DEPENDENCY_AUDIT.md`](DEPENDENCY_AUDIT.md).

---

## P2-4 — Performance claims are not supportable

**Measured** — `bench/results/latest.md` reports `sum_loop` at 4.00x faster than
C. `bench/c/sum_loop.c:6` declares `volatile int64_t n = 100000000;`, which
prevents the compiler from hoisting the loop bound out of memory. The comparison
is against a deliberately weakened baseline. `array_map` is 0.96x, i.e. slower.

**Scope** — Phase 8. Regenerate every number with baselines that do not defeat
optimization, and withdraw the 4.00x claim until then.

---

## P2-5 — Module resolution and loop control defects

- `tests/test_module_loader.py` (3): `ModuleNotFoundError: Module 'test.module'
  not found` — dot-separated names are not resolved
  (`src/null_system/lang/module_loader.py:132`). Circular-import detection also
  fails (2 of the 3).
- `tests/lang/test_loop_control.py` (2): `continue` inside `for` skips the
  increment step, so the loop does not advance.
- `tests/test_io_operations.py` (1): writing multiline content produces literal
  `\n` instead of newlines — an escaping bug in the write path.

**Scope** — small, independent fixes.

---

## P2-6 — Repository hygiene

- `venv/` is tracked: 3,676 files, 1,067 of them `.pyc`, despite `.gitignore`
  listing both. Every test run dirties the tree.
- A file literally named `=0.12.0` is tracked at the repo root; it is 57 lines of
  `pip install` output from an unquoted version specifier.
- `pyproject.toml` declares 6 dependencies, `requirements.txt` declares 16, three
  of those (`scipy`, `onnxruntime`, `httpx`) are imported nowhere, and four
  imported packages (`opentelemetry`, `sentry_sdk`, `prometheus_client`,
  `requests`) are declared nowhere.

**Scope** — trivial, and it should be done first because it makes every later
diff readable.

---

## P0-9 — `SuperBitToken` silently dropped its bit width (found and fixed in Phase 2)

**Reproduction** — `pytest tests/superbit/test_tokens.py`:

```
E       AssertionError: assert 1 == 6
E        +  where 1 = SuperBitToken('SET', operand=1).bit_width
```

**Root cause** — `src/null_system/superbit/tokens.py` documents the constructor
as `SuperBitToken(symbol, bits, bit_width)`, but the dataclass had only
`(opcode, operand, metadata)`, so a third positional argument landed in
`metadata` and `bit_width` was a read-only property derived from
`operand.bit_length()`. A 6-bit `SET` token therefore occupied 1 bit.

**Blast radius** — `SuperBitGroup.to_byte()` packed every token as narrow as its
value, so encoded bytes were wrong; 6 tests failed. `encoder.py` and
`SuperBitGroup.from_byte` both construct tokens with an explicit width and were
affected.

**Fix** — `bit_width` is a real field with a `__post_init__` fallback to the old
derived value; `to_bytes` / `from_bytes` carry the width; `SuperBitStream` now
delegates to the token serializer instead of duplicating the format, and its
deserializer reuses `SuperBitToken.from_bytes`. `pytest tests/superbit` → 71
passed, `tests/test_security.py` → 17 passed.

---

## P2-2b — High compression does not compress interleaved repeats (open)

**Reproduction** — `pytest tests/test_compression.py::TestAdvancedCompressionPass::test_high_compression`:

```
E       AssertionError: assert 100 < 100
```

**Root cause** — `AdvancedCompressionPass._compress_high` learns a dictionary,
replaces each token with a `DICT` token, then run-length encodes. The test data
is `LOAD_CONST i % 10` for `i in range(100)`, so after dictionary substitution
no two adjacent tokens are equal and RLE finds no runs; the token count is
unchanged. The pass is not wrong, it is simply incapable of this pattern, and the
`compression_ratio` it reports counts tokens rather than bytes.

**Scope** — needs a real entropy or pattern coder (or a byte-size metric), which
is a design decision, not a bug fix. Left open and recorded here rather than
silently relaxed. `tests/test_compression.py::TestRunLengthEncoder::test_decode_runs`
was a wrong test expectation (a first run of 3 occupies indices 0–2, so
`BINARY_ADD` starts at index 3); the test was corrected, `decode` was already
right.

---

## Suggested order

1. **P2-6** — hygiene. Trivial, unblocks clean diffs.
2. ~~**P0-3, P0-4**~~ — done in Phase 2, along with P0-9 (token bit width).
3. ~~**P0-1, P0-2**~~ — done: `match` branches correctly and float literals lex
   and lower in `bootstrap/`.
4. **P0-5** — the differential harness, which makes the remaining work verifiable.
5. **P2-5, P2-2** — small independent fixes. (P1-6 and P1-8 are done.)
6. **P1-1, P1-2/P1-4, P1-3** — design decisions, in that order.
7. **P2-1** — decide whether the TypeScript tree lives.
8. **P2-4** — regenerate performance numbers honestly.
