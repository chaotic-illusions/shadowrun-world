#!/usr/bin/env python3
"""Fail on mojibake, UTF-8 BOM, or invalid UTF-8 in source text, and on any non-ASCII
character in frontend source (frontend/**/*.html, .js, .css).

Elsewhere, legitimate Unicode (accented letters, currency signs, typographic
punctuation, etc.) is allowed as long as it's clean, correctly-encoded
UTF-8: only text that shows signs of double-encoding corruption (e.g. UTF-8
bytes misread as Latin-1/cp1252 and re-saved) is rejected. The frontend is
ASCII-only (AGENTS.md): entities in markup, \\uXXXX escapes in JavaScript.
"""

from __future__ import annotations

import argparse
import codecs
import subprocess
import sys
from pathlib import Path

TEXT_EXTENSIONS = {
    ".py",
    ".md",
    ".html",
    ".js",
    ".css",
    ".json",
    ".yml",
    ".yaml",
    ".ini",
    ".txt",
    ".bat",
    ".sh",
    ".mako",
    ".ps1",
    ".toml",
}

EXCLUDED_DIRS = {
    ".git",
    ".venv",
    "node_modules",
    "chat-session-resources",
    "workspaceStorage",
    "__pycache__",
    "reference-private",
}

# Lone Latin-1 lead bytes that signal UTF-8 mis-decoded as cp1252 ("mojibake"). This is a
# deliberate ASCII-repo trade-off: a legitimate accented proper noun in a .md/.txt (e.g. "Faure"
# spelled with an accent) would also trip these, so keep prose ASCII or extend the allowlist.
MOJIBAKE_MARKERS = ("\u00e2", "\u00c3", "\u00c2", "\ufffd")
FRONTEND_ASCII_EXTENSIONS = {".html", ".js", ".css"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Check source text files for encoding hygiene issues."
    )
    parser.add_argument(
        "--root",
        default=".",
        help="Repository root (default: current directory).",
    )
    parser.add_argument(
        "--staged",
        action="store_true",
        help="Only check staged files (for pre-commit).",
    )
    return parser.parse_args()


def _rel(path: Path, root: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def get_staged_files(root: Path) -> list[Path]:
    proc = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
        cwd=root,
        text=True,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        return []

    files: list[Path] = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        p = root / line
        if set(Path(line).parts).intersection(EXCLUDED_DIRS):
            continue
        if p.is_file() and p.suffix.lower() in TEXT_EXTENSIONS:
            files.append(p)
    return files


def iter_repo_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for p in root.rglob("*"):
        if not p.is_file():
            continue

        rel_parts = set(p.relative_to(root).parts)
        if rel_parts.intersection(EXCLUDED_DIRS):
            continue

        if p.suffix.lower() in TEXT_EXTENSIONS:
            files.append(p)

    return files


def check_file(path: Path) -> list[str]:
    issues: list[str] = []
    data = path.read_bytes()

    if data.startswith(codecs.BOM_UTF8):
        issues.append("UTF-8 BOM detected")

    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        issues.append(
            f"invalid UTF-8 at byte {exc.start}: expected UTF-8 without legacy encoding"
        )
        return issues

    for marker in MOJIBAKE_MARKERS:
        if marker in text:
            issues.append(f"mojibake marker found: {marker!r} (U+{ord(marker):04X})")

    # Frontend source is ASCII-only (AGENTS.md): glyphs go in as HTML entities (&mdash;) in markup
    # and \uXXXX escapes in JavaScript strings.
    if "frontend" in path.parts and path.suffix.lower() in FRONTEND_ASCII_EXTENSIONS:
        for lineno, line in enumerate(text.splitlines(), 1):
            bad = next((ch for ch in line if ord(ch) > 127), None)
            if bad is not None:
                issues.append(f"line {lineno}: non-ASCII U+{ord(bad):04X} in frontend source "
                              "(use an HTML entity or a \\u escape)")
                break

    return issues


def main() -> int:
    args = parse_args()
    root = Path(args.root).resolve()

    files = get_staged_files(root) if args.staged else iter_repo_files(root)
    if args.staged and not files:
        print("Text hygiene check: no staged text files.")
        return 0

    failures: list[tuple[Path, list[str]]] = []
    for path in files:
        issues = check_file(path)
        if issues:
            failures.append((path, issues))

    if not failures:
        print(f"Text hygiene check passed ({len(files)} files scanned).")
        return 0

    print(f"Text hygiene check failed in {len(failures)} file(s):")
    for path, issues in failures:
        rel = _rel(path, root)
        print(f"- {rel}")
        for issue in issues:
            print(f"  - {issue}")

    print("Fix encoding/content issues before committing.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
