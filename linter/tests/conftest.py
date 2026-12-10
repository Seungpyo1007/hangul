import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hangul_lint.config import Config  # noqa: E402
from hangul_lint.engine import fix_text, lint_text  # noqa: E402


def lint(text, rules=None, **cfg):
    only = set(rules) if rules else None
    return lint_text(text, "t.md", Config(**cfg), "full", only=only).findings


def pairs(text, prefix=None, **kw):
    """(규칙, 원문 조각, 고친 조각) 목록."""
    out = []
    for f in lint(text, **kw):
        if prefix and not f.rule.startswith(prefix):
            continue
        out.append((f.rule, f.old, f.new))
    return out


def fixed(text, include_warnings=False, **cfg):
    return fix_text(text, "t.md", Config(**cfg), "full", include_warnings=include_warnings)[0]
