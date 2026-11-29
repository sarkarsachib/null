"""Tests for the first self-hosted Null compiler stage (bootstrap/lexer.null)."""

from pathlib import Path

from null_system.lang.compiler import NullLangCompiler
from null_system.lang.modern.modern_rust import ModernRustParser
from null_system.vm.vm import NullVM

ROOT = Path(__file__).resolve().parents[2]

EXPECTED = [
    "KEYWORD fn",
    "IDENT add",
    "PUNCT (",
    "IDENT a",
    "PUNCT :",
    "IDENT Num",
    "PUNCT ,",
    "IDENT b",
    "PUNCT :",
    "IDENT Num",
    "PUNCT )",
    "PUNCT ->",
    "IDENT Num",
    "PUNCT {",
    "KEYWORD return",
    "IDENT a",
    "PUNCT +",
    "IDENT b",
    "PUNCT ;",
    "PUNCT }",
    "KEYWORD let",
    "IDENT total",
    "PUNCT =",
    "IDENT add",
    "PUNCT (",
    "NUMBER 2",
    "PUNCT ,",
    "NUMBER 3",
    "PUNCT )",
    "PUNCT ;",
    "KEYWORD println",
    "PUNCT (",
    "IDENT total",
    "PUNCT )",
    "PUNCT ;",
    "KEYWORD let",
    "IDENT label",
    "PUNCT =",
    "STRING null",
    "PUNCT ;",
    "KEYWORD SET",
    "IDENT legacy",
    "KEYWORD TO",
    "NUMBER 7",
]


def test_self_hosted_lexer_tokenizes_dual_syntax_sample(monkeypatch):
    monkeypatch.chdir(ROOT)
    source = (ROOT / "bootstrap" / "lexer.null").read_text()
    ast = ModernRustParser().parse(source)
    stream = NullLangCompiler().compile(ast)
    result = NullVM().execute(stream)

    assert result.success, result.error
    assert result.output == EXPECTED


def _tokenize(tmp_path, monkeypatch, program: str) -> list[str]:
    """Run bootstrap/lexer.null on ``program`` staged as bootstrap/input.null."""
    stream = NullLangCompiler().compile(
        ModernRustParser().parse((ROOT / "bootstrap" / "lexer.null").read_text())
    )
    workdir = tmp_path / "run"
    (workdir / "bootstrap").mkdir(parents=True)
    (workdir / "bootstrap" / "input.null").write_text(program)
    monkeypatch.chdir(workdir)
    result = NullVM().execute(stream)
    assert result.success, result.error
    return result.output


def test_self_hosted_lexer_scans_float_literals(tmp_path, monkeypatch):
    output = _tokenize(tmp_path, monkeypatch, "let x = 3.5;\n")

    assert output == [
        "KEYWORD let",
        "IDENT x",
        "PUNCT =",
        "NUMBER 3.5",
        "PUNCT ;",
    ]


def test_self_hosted_lexer_keeps_range_and_member_access_intact(tmp_path, monkeypatch):
    output = _tokenize(tmp_path, monkeypatch, "let r = 1..3;\nlet m = a.b;\n")

    assert output == [
        "KEYWORD let",
        "IDENT r",
        "PUNCT =",
        "NUMBER 1",
        "PUNCT ..",
        "NUMBER 3",
        "PUNCT ;",
        "KEYWORD let",
        "IDENT m",
        "PUNCT =",
        "IDENT a",
        "PUNCT .",
        "IDENT b",
        "PUNCT ;",
    ]
