"""R5 용어 혼용.

- 기본 용어 묶음(data/terms.tsv): 한 문서에서 같은 개념의 말을 섞어 쓰면 소수 쪽을 표시한다.
  어느 쪽이 맞는지는 정하지 않는다(경고, 자동 수정 없음).
- 프로젝트 용어집(.hangul/glossary.tsv): 선호 용어를 강제한다. 답이 하나라 자동 수정 대상이다.
  열: preferred, variants(|로 구분), level(error|warning, 기본 warning), note

긴 항목부터 대조하고 이미 잡은 구간과 겹치면 건너뛴다.
"""

from __future__ import annotations

import functools
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from ..data import builtin, read_tsv
from ..document import Document, Finding
from ..hangul import final_class
from ..particles import adjust_after

WINDOW = 12
_PARTICLE_OR_END = r"(?=[은는이가을를의에와과로도만]|[^가-힣]|$)"


@dataclass(frozen=True)
class Term:
    group: str
    term: str
    preferred: bool
    rx: re.Pattern
    exclude: re.Pattern | None


def _pattern(term: str, boundary: str) -> re.Pattern:
    esc = re.escape(term).replace(r"\ ", r"\s+")
    if term.isascii():
        return re.compile(rf"(?<![A-Za-z0-9]){esc}(?![A-Za-z0-9])")
    if boundary == "short":
        return re.compile(rf"(?<![가-힣]){esc}{_PARTICLE_OR_END}")
    if boundary == "left":
        return re.compile(rf"(?<![가-힣]){esc}")
    return re.compile(esc)


@functools.cache
def default_terms() -> tuple[Term, ...]:
    out = []
    for row in builtin("terms.tsv"):
        ex = re.compile(row["exclude"]) if row.get("exclude") else None
        out.append(
            Term(row["group"], row["term"], row.get("preferred") == "1", _pattern(row["term"], row.get("boundary", "any")), ex)
        )
    out.sort(key=lambda t: -len(t.term))
    return tuple(out)


@dataclass(frozen=True)
class GlossaryEntry:
    preferred: str
    variant: str
    level: str
    note: str
    rx: re.Pattern
    pref_rx: re.Pattern


@functools.cache
def load_glossary(path: str, mtime: float) -> tuple[GlossaryEntry, ...]:
    out = []
    for row in read_tsv(path):
        pref = row.get("preferred", "")
        if not pref:
            continue
        level = row.get("level") or "warning"
        if level not in ("error", "warning"):
            level = "warning"
        for v in (x.strip() for x in row.get("variants", "").split("|")):
            if not v or v == pref:
                continue
            boundary = "left" if len(v) <= 2 else "any"
            out.append(GlossaryEntry(pref, v, level, row.get("note", ""), _pattern(v, boundary), _pattern(pref, "any")))
    out.sort(key=lambda e: -len(e.variant))
    return tuple(out)


def _overlaps(spans, a, b) -> bool:
    return any(a < y and x < b for x, y in spans)


def check(doc: Document, ctx) -> list[Finding]:
    text, src = doc.text, doc.src
    out: list[Finding] = []
    claimed: list[tuple[int, int]] = []

    # ---- 프로젝트 용어집
    gpath = ctx.config.glossary_path
    if gpath is not None:
        try:
            entries = load_glossary(str(gpath), Path(gpath).stat().st_mtime)
        except OSError:
            entries = ()
        pref_spans: dict[str, list[tuple[int, int]]] = {}
        for e in entries:
            if e.preferred not in pref_spans:
                pref_spans[e.preferred] = [m.span() for m in e.pref_rx.finditer(text)]
            for m in e.rx.finditer(text):
                s, t = m.span()
                if _overlaps(claimed, s, t) or _overlaps(pref_spans[e.preferred], s, t):
                    continue
                new, end = e.preferred, t
                oc, nc = final_class(e.variant[-1]), final_class(e.preferred[-1])
                if nc and oc != nc:
                    adj = adjust_after(text, t, nc)
                    if adj:
                        end, new = t + adj[0], e.preferred + adj[1]
                claimed.append((s, t))
                out.append(
                    Finding(
                        rule="R5.glossary",
                        level=e.level,
                        start=s,
                        end=end,
                        message=f"프로젝트 용어집: {e.preferred}" + (f" ({e.note})" if e.note else ""),
                        old=src[s:end],
                        new=new,
                        fixable=True,
                        canonical=e.preferred,
                    )
                )

    # ---- 기본 용어 묶음(혼용만)
    allow = ctx.config.allow
    hits: dict[str, list[tuple[Term, int, int]]] = defaultdict(list)
    for t in default_terms():
        if t.term in allow:
            continue
        for m in t.rx.finditer(text):
            s, e = m.span()
            if _overlaps(claimed, s, e):
                continue
            if t.exclude and t.exclude.search(src[max(0, s - WINDOW) : e + WINDOW]):
                continue
            claimed.append((s, e))
            hits[t.group].append((t, s, e))
    for group, items in hits.items():
        counts = Counter(t.term for t, _, _ in items)
        if len(counts) < 2:
            continue
        pref = next((t.term for t, _, _ in items if t.preferred), None)
        target = max(counts, key=lambda k: (counts[k], k == pref))
        summary = ", ".join(f"{k} {n}" for k, n in counts.most_common())
        for t, s, e in items:
            if t.term == target:
                continue
            out.append(
                Finding(
                    rule="R5.mixed",
                    level="warning",
                    start=s,
                    end=e,
                    message=f"용어 혼용({summary}): 한 가지로 통일한다. 문서 다수는 '{target}'",
                    old=src[s:e],
                    canonical=target,
                )
            )
    return out
