import ast
import io
import json
import re
import sys
import tokenize
from pathlib import Path

BASELINE = Path("lint-rules/comments-baseline.json")
FOLDERS = ("mathutrice", "tests", "scripts")
NOQA = r"noqa(:\s*[A-Z]+\d+([,\s]+[A-Z]+\d+)*)?"
PYTHON_DIRECTIVE = re.compile(
    rf"(#\s*({NOQA}|ruff:\s*({NOQA}|isort:\s*\w+)|fmt:\s*(on|off|skip)"
    r"|type:\s*ignore(\[[\w\s,-]+\])?|pragma:\s*no \w+"
    r"""|mypy:\s*[\w-]+(\s*=\s*("[^"]*"|\S+))?)\s*)+"""
)
SHELL_DIRECTIVE = re.compile(r"#\s*shellcheck(\s+[\w-]+=\S+)+\s*")
SHELL_COMMENT = re.compile(
    r"""\\.|'[^']*'|"(?:\\.|[^"\\])*"|\$\{[^}]*\}|(?<![^\s;&|()])(#[^\n]*)""",
    re.DOTALL,
)
DOCSTRING_OWNERS = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def python_comments(source: str) -> int:
    tokens = tokenize.generate_tokens(io.StringIO(source).readline)
    hashes = sum(
        1
        for token in tokens
        if token.type == tokenize.COMMENT
        and not PYTHON_DIRECTIVE.fullmatch(token.string)
        and not (token.start == (1, 0) and token.string.startswith("#!"))
    )
    docstrings = sum(
        1
        for node in ast.walk(ast.parse(source))
        if isinstance(node, DOCSTRING_OWNERS) and ast.get_docstring(node) is not None
    )
    return hashes + docstrings


def shell_comments(source: str) -> int:
    return sum(
        1
        for match in SHELL_COMMENT.finditer(source)
        if match[1]
        and not SHELL_DIRECTIVE.fullmatch(match[1])
        and not (match.start() == 0 and match[1].startswith("#!"))
    )


def count(path: Path) -> int:
    source = path.read_text(encoding="utf-8")
    return python_comments(source) if path.suffix == ".py" else shell_comments(source)


def main() -> int:
    if not BASELINE.exists():
        print(
            f"No {BASELINE} here. Run this from the repository root.", file=sys.stderr
        )
        return 2

    baseline: dict[str, int] = json.loads(BASELINE.read_text(encoding="utf-8"))
    files = {
        path.as_posix(): path
        for folder in FOLDERS
        for pattern in ("*.py", "*.sh")
        for path in Path(folder).rglob(pattern)
    }
    failures = [
        f"{name}: in {BASELINE}, and not a file this checks: remove its entry."
        for name in baseline
        if name not in files
    ]
    for name, path in sorted(files.items()):
        found, allowed = count(path), baseline.get(name, 0)
        if found > allowed:
            failures.append(
                f"{name}: {found} comments and docstrings, and it may hold {allowed}."
                " Delete the new one. If it holds a decision that is hard to reverse,"
                " surprising and a real trade-off, write it into an ADR in docs/adr/;"
                " if it fixes what a term means, into GLOSSARY.md; if it excuses a"
                " shortcut, open an issue."
            )
        elif found < allowed:
            failures.append(
                f"{name}: {found} comments and docstrings, fewer than the {allowed}"
                f" {BASELINE} allows: lower its entry to {found}, or remove it at 0."
            )
    for failure in failures:
        print(failure, file=sys.stderr)
    if failures:
        return 1

    print(f"No new comment in {len(files)} files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
