#!/usr/bin/env python3
"""Compile every .py in the tree with warnings fatal.

An invalid escape sequence like "\\]" in a non-raw string is a
DeprecationWarning today, a SyntaxWarning on 3.12+, and is slated to become
a SyntaxError. Nothing else in the suite looks at warnings, so without this
the renderer can carry one for months and then stop importing on a Python
nobody has installed yet.
"""
import pathlib
import py_compile
import sys
import tempfile
import warnings

SKIP = {".git", "node_modules", ".venv", "__pycache__"}


def main(root="."):
    warnings.simplefilter("error")
    bad = []
    files = 0
    with tempfile.TemporaryDirectory() as tmp:
        out = str(pathlib.Path(tmp) / "out.pyc")
        for f in sorted(pathlib.Path(root).rglob("*.py")):
            if SKIP & set(f.parts):
                continue
            files += 1
            try:
                py_compile.compile(str(f), cfile=out, doraise=True)
            except Exception as exc:
                bad.append("%s\n    %s" % (f, exc))
    for b in bad:
        print("WARN " + b)
    print("compiled %d files, %d with warnings" % (files, len(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
