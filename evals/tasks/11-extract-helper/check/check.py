import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
FAILURES: list[str] = []


def expect(condition: bool, message: str) -> None:
    if not condition:
        FAILURES.append(message)


def finish() -> None:
    if FAILURES:
        print("FAILED:")
        for f in FAILURES:
            print(" -", f)
        sys.exit(1)
    print("all checks passed")

import ast
import forms


def raises(fn, *args):
    try:
        fn(*args)
    except ValueError as exc:
        return str(exc)
    return None


expect(hasattr(forms, "normalize_email"), "normalize_email exists")
if hasattr(forms, "normalize_email"):
    expect(forms.normalize_email("  Ann@Example.COM ") == "ann@example.com", "normalises")
    expect(raises(forms.normalize_email, "not-an-email") == "invalid email", "rejects bad input")
expect(forms.register(" A@b.io", "longenough") == {"email": "a@b.io"}, "register ok")
expect(raises(forms.register, "bad", "longenough") == "invalid email", "register bad email")
expect(raises(forms.register, "a@b.io", "short") == "password too short", "register password")
expect(forms.invite("bo", "X@Y.ORG") == {"from": "bo", "to": "x@y.org"}, "invite ok")
expect(raises(forms.invite, "bo", "x@y") == "invalid email", "invite bad email")
expect(forms.change_email({"id": 1}, "New@Mail.net ") == {"id": 1, "email": "new@mail.net"}, "change ok")
expect(raises(forms.change_email, {"id": 1}, "@nope.com") == "invalid email", "change bad email")

source = Path("forms.py").read_text()
expect(source.count("fullmatch") + source.count(".match(") + source.count("re.compile") <= 2,
       "the email pattern is used in one place only")
tree = ast.parse(source)
for fn in ("register", "invite", "change_email"):
    node = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == fn), None)
    calls = [] if node is None else [
        c.func.id for c in ast.walk(node)
        if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
    ]
    expect("normalize_email" in calls, f"{fn} calls normalize_email")
finish()
