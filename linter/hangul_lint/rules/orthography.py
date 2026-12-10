"""R1 표기: 외래어 표기, 사이시옷, 맞춤법, 띄어쓰기.

사전 목록(data/orthography.tsv)과 몇 가지 규칙형 검사(율/률, 'ㄹ 수 있다', '는 것')로 이뤄진다.
띄어쓰기는 낱말 목록 방식으로만 고친다. 'ㄹ 받침 + 수 있다' 같은 일반 규칙은 '실수 없이'를
'실 수 없이'로 망가뜨리므로 예외 목록을 함께 둔다.
"""

from __future__ import annotations

import functools
import re
from dataclasses import dataclass

from ..data import builtin
from ..document import Document, Finding
from ..hangul import RIEUL_FINAL, final_class, jong
from ..particles import adjust_after

KIND_RULE = {
    "loanword": "R1.loanword",
    "saisiot": "R1.saisiot",
    "spelling": "R1.spelling",
    "spacing": "R1.spacing",
}
WINDOW = 12  # 제외 패턴을 찾는 앞뒤 글자 수 (humanize-korean lexical_layer.py와 같은 값)


@dataclass(frozen=True)
class Entry:
    variant: str
    canonical: str
    rule: str
    group: str
    level: str
    exclude: re.Pattern | None
    note: str
    pattern: re.Pattern
    doc_exclude: re.Pattern | None = None


@functools.cache
def entries() -> tuple[Entry, ...]:
    out = []
    for row in builtin("orthography.tsv"):
        v = row["variant"]
        left = row.get("boundary") == "left"
        pat = re.compile(("(?<![가-힣A-Za-z0-9])" if left else "") + re.escape(v))
        ex = re.compile(row["exclude"]) if row.get("exclude") else None
        out.append(
            Entry(
                variant=v,
                canonical=row["canonical"],
                rule=KIND_RULE[row["kind"]],
                group=row.get("group") or "standard",
                level=row.get("level") or "error",
                exclude=ex,
                note=row.get("note", ""),
                pattern=pat,
                doc_exclude=re.compile(row["doc_exclude"]) if row.get("doc_exclude") else None,
            )
        )
    out.sort(key=lambda e: -len(e.variant))
    return tuple(out)


def _overlaps(claimed: list[tuple[int, int]], a: int, b: int) -> bool:
    return any(a < cb and ca < b for ca, cb in claimed)


def check(doc: Document, ctx) -> list[Finding]:
    cfg = ctx.config
    text, src = doc.text, doc.src
    claimed: list[tuple[int, int]] = []
    out: list[Finding] = []

    for e in entries():
        if e.variant in cfg.allow:
            continue
        level = e.level
        if e.group == "contested":
            if cfg.contested == "off":
                continue
            if cfg.contested == "warn":
                level = "warning"
        if e.doc_exclude and e.doc_exclude.search(src):
            continue
        for m in e.pattern.finditer(text):
            s, t = m.span()
            if _overlaps(claimed, s, t):
                continue
            if e.exclude and e.exclude.search(src[max(0, s - WINDOW) : t + WINDOW]):
                continue
            new, end = e.canonical, t
            oc, nc = final_class(e.variant[-1]), final_class(e.canonical[-1])
            if oc and nc and oc != nc:
                adj = adjust_after(text, t, nc)
                if adj:
                    n, form = adj
                    end, new = t + n, e.canonical + form
            claimed.append((s, t))
            out.append(
                Finding(
                    rule=e.rule,
                    level=level,
                    start=s,
                    end=end,
                    message=e.note or "표준 표기",
                    old=src[s:end],
                    new=new,
                    fixable=level == "error",
                    canonical=e.canonical,
                )
            )

    out += _rate(doc, claimed)
    out += _su_itda(doc, claimed)
    out += _dependent_noun(doc, claimed)
    return out


# ------------------------------------------------------------------ 율/률
# 한글 맞춤법 제11항 붙임1: 모음이나 ㄴ 받침 뒤의 '률'은 '율'로 적는다.
_RATE = re.compile(r"([가-힣])(율|률)(?=[은는이가을를의에와과로도만]|[^가-힣]|$)")


def _rate(doc: Document, claimed) -> list[Finding]:
    out = []
    for m in _RATE.finditer(doc.text):
        prev, got = m.group(1), m.group(2)
        j = jong(prev)
        want = "율" if j in (0, 4) else "률"  # 0=받침 없음, 4=ㄴ
        if got == want:
            continue
        s, t = m.start(2), m.end(2)
        if _overlaps(claimed, s, t):
            continue
        out.append(
            Finding(
                rule="R1.spelling",
                level="error",
                start=s,
                end=t,
                message="모음이나 ㄴ 받침 뒤에는 '율', 그 밖에는 '률'(한글 맞춤법 제11항)",
                old=got,
                new=want,
                fixable=True,
            )
        )
    return out


# ------------------------------------------------------------------ ㄹ 수 있다
# '할수 있다', '할 수있다' → '할 수 있다'. '실수 없이', '필수가 없다' 같은 명사는 건너뛴다.
_SU = re.compile(rf"(?<![가-힣])([가-힣]*[{RIEUL_FINAL}])( ?)수(도|는|가|밖에|조차)?( ?)(?=[있없])")
_SU_WORD_BLOCK = {"실", "필", "술", "말", "별", "일", "홀"}  # 실수·필수·술수·말수·별수·일수·홀수
_SU_SUFFIX_BLOCK = ("필", "술", "별", "홀")


def _su_itda(doc: Document, claimed) -> list[Finding]:
    out = []
    for m in _SU.finditer(doc.text):
        word, gap_a, part, gap_b = m.group(1), m.group(2), m.group(3) or "", m.group(4)
        if gap_a and gap_b:
            continue
        if word in _SU_WORD_BLOCK or (len(word) > 1 and word.endswith(_SU_SUFFIX_BLOCK)):
            continue
        s, t = m.span()
        if _overlaps(claimed, s, t):
            continue
        new = f"{word} 수{part} "
        out.append(
            Finding(
                rule="R1.spacing",
                level="error",
                start=s,
                end=t,
                message="의존 명사 '수'는 띄어 쓴다",
                old=doc.src[s:t],
                new=new,
                fixable=True,
            )
        )
    return out


# ------------------------------------------------------------------ 는 것, 할 때
_GEOT = re.compile(r"(?<=[는을할될])것|(?<=[을할될])때")


def _dependent_noun(doc: Document, claimed) -> list[Finding]:
    out = []
    for m in _GEOT.finditer(doc.text):
        s, t = m.start() - 1, m.end()
        if _overlaps(claimed, s, t):
            continue
        old = doc.src[s:t]
        out.append(
            Finding(
                rule="R1.spacing",
                level="error",
                start=s,
                end=t,
                message=f"의존 명사 '{m.group(0)}'은 띄어 쓴다" if m.group(0) == "것" else "명사 '때'는 띄어 쓴다",
                old=old,
                new=old[0] + " " + old[1],
                fixable=True,
            )
        )
    return out
