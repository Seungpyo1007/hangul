"""규칙을 돌려 결과를 모으고 자동 수정 가능 여부를 최종 판단한다."""

from __future__ import annotations

import re

from dataclasses import dataclass, field

from .config import Config
from .document import Document, Finding
from .fix import apply_fixes
from .rules import RULES

LIGHT_RULES = ("R1", "R2")  # 설정 파일이 없는 곳(개인 노트 등)에서는 표기·조사 오류만 알린다
LEXICAL = ("R1", "R5", "R6")  # 같은 줄에 바른 형태가 있으면 자동 수정하지 않는 규칙(용어 대조표 보호)


@dataclass
class Context:
    config: Config
    mode: str = "full"  # full | light


@dataclass
class Result:
    path: str | None
    doc: Document
    findings: list[Finding] = field(default_factory=list)  # 위치가 있는 결과
    notes: list[Finding] = field(default_factory=list)  # 문서 단위 요약

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.level == "error"]

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.level == "warning"]


def _family(rule: str) -> str:
    return rule.split(".", 1)[0]


def lint_text(text: str, path: str | None = None, config: Config | None = None, mode: str = "full",
              only: set[str] | None = None) -> Result:
    cfg = config or Config()
    doc = Document.from_text(text, path)
    ctx = Context(cfg, mode)
    found: list[Finding] = []
    notes: list[Finding] = []
    for rid, fn in RULES:
        if mode == "light" and rid not in LIGHT_RULES:
            continue
        if only and rid not in only:
            continue
        if not cfg.rule_enabled(rid):
            continue
        for f in fn(doc, ctx):
            if not cfg.rule_enabled(f.rule):
                continue
            if mode == "light" and f.level != "error":
                continue
            if f.scope == "doc":
                notes.append(f)
                continue
            if doc.disabled_for(f.start, f.rule):
                continue
            found.append(f)

    # 같은 구간을 표기(R1)와 용어(R5)가 함께 잡으면 표기만 남긴다
    r1 = [(f.start, f.end) for f in found if _family(f.rule) == "R1"]
    found = [
        f for f in found
        if not (_family(f.rule) == "R5" and f.rule != "R5.glossary" and any(f.start < b and a < f.end for a, b in r1))
    ]
    # 위치 없는 요약은 그 규칙의 결과가 남아 있을 때만 보인다
    fams = {_family(f.rule) for f in found}
    notes = [n for n in notes if _family(n.rule) in fams]

    for f in found:
        _finalize(doc, f)
    found.sort(key=lambda f: (f.start, f.rule))
    return Result(path, doc, found, notes)


_ARROW = re.compile(r"→|⇒|->|=>")


def _paren_dup(src: str, f: Finding) -> bool:
    """고친 말이 바로 옆 괄호 풀이와 같아지는지: 고객사(테넌트), 테넌트(고객사)."""
    canon = (f.canonical or f.new or "").strip()
    if not canon:
        return False
    after = re.match(r"\(\s*" + re.escape(canon) + r"\s*[,)]", src[f.end : f.end + len(canon) + 8])
    before = re.search(re.escape(canon) + r"\s*\(\s*$", src[max(0, f.start - len(canon) - 4) : f.start])
    return bool(after or before)


def _finalize(doc: Document, f: Finding) -> None:
    f.line, f.col = doc.line_col(f.start)
    a, b = doc.word_span(f.start, max(f.end, f.start))
    f.context = doc.src[a:b]
    if f.new is not None:
        f.context_new = doc.src[a : f.start] + f.new + doc.src[f.end : b]
    if not f.fixable or f.new is None:
        f.fixable = False
        return
    if not doc.is_nfc:
        f.fixable = False
    elif _ARROW.search(f.context):  # '메세지→메시지'처럼 고치는 예를 보여 주는 조각
        f.fixable = False
    elif _paren_dup(doc.src, f):  # '고객사(테넌트)'를 고치면 '테넌트(테넌트)'가 된다
        f.fixable = False
    elif doc.in_quote(f.start, f.end):
        f.fixable = False
    elif _family(f.rule) in LEXICAL and f.canonical:
        line = doc.line_text(f.line)
        if f.canonical in line:
            f.fixable = False


def fix_text(text: str, path: str | None = None, config: Config | None = None, mode: str = "full",
             include_warnings: bool = False, rounds: int = 3) -> tuple[str, list[Finding], Result]:
    """고칠 수 있는 것을 고친 글, 적용한 수정 목록, 고친 뒤의 검사 결과."""
    applied: list[Finding] = []
    cur = text
    res = lint_text(cur, path, config, mode)
    for _ in range(rounds):
        new, done = apply_fixes(cur, res.findings, include_warnings=include_warnings)
        if not done:
            break
        applied += done
        cur = new
        res = lint_text(cur, path, config, mode)
    return cur, applied, res
