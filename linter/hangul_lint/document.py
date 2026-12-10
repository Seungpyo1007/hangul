"""검사 대상 문서: 원문, 마스킹한 글, 단위·문장, 위치 계산."""

from __future__ import annotations

import bisect
import unicodedata
from dataclasses import dataclass, field

from .markdown import MaskedDoc, mask_markdown
from .segment import Sentence, Unit, build_units, classify, split_sentences


@dataclass
class Finding:
    rule: str  # 예: "R1.loanword"
    level: str  # "error" | "warning"
    start: int
    end: int
    message: str
    old: str
    new: str | None = None  # 고칠 답(하나일 때)
    fixable: bool = False  # 자동 수정 가능 여부(엔진이 최종 판단)
    scope: str = "span"  # "span" | "doc"
    canonical: str | None = None  # 바른 형태(같은 줄에 있으면 자동 수정하지 않는다)
    line: int = 0
    col: int = 0
    context: str = ""  # 앞뒤 어절까지 넓힌 원문 조각
    context_new: str | None = None  # 그 조각을 고친 모양

    def key(self) -> tuple:
        return (self.start, self.end, self.rule)

    def to_dict(self) -> dict:
        return {
            "rule": self.rule,
            "level": self.level,
            "line": self.line,
            "col": self.col,
            "old": self.old,
            "new": self.new,
            "message": self.message,
            "fixable": self.fixable,
            "scope": self.scope,
            "context": self.context,
            "context_new": self.context_new,
        }


@dataclass
class Document:
    src: str  # NFC로 정규화한 원문(분석·위치 기준)
    path: str | None = None
    is_nfc: bool = True
    md: MaskedDoc = field(init=False)
    units: list[Unit] = field(init=False)
    sentences: list[Sentence] = field(init=False)
    _line_starts: list[int] = field(init=False)
    _sent_starts: list[int] = field(init=False)
    _classes: dict[int, str] = field(init=False, default_factory=dict)
    unit_sentences: dict[int, list[int]] = field(init=False, default_factory=dict)
    cache: dict = field(init=False, default_factory=dict)  # 규칙끼리 나눠 쓰는 계산 결과

    @classmethod
    def from_text(cls, text: str, path: str | None = None) -> "Document":
        nfc = unicodedata.normalize("NFC", text)
        return cls(src=nfc, path=path, is_nfc=(nfc == text))

    def __post_init__(self) -> None:
        self.md = mask_markdown(self.src)
        self.units = build_units(self.md)
        self.sentences = split_sentences(self.md, self.units)
        self._line_starts = [ln.start for ln in self.md.lines]
        self._sent_starts = [s.start for s in self.sentences]
        self._classes = {}
        self.unit_sentences = {}
        for i, s in enumerate(self.sentences):
            self.unit_sentences.setdefault(s.unit, []).append(i)
        self.cache = {}

    # ---- 위치
    @property
    def text(self) -> str:
        return self.md.text

    def line_col(self, offset: int) -> tuple[int, int]:
        i = bisect.bisect_right(self._line_starts, offset) - 1
        i = max(i, 0)
        return i + 1, offset - self._line_starts[i] + 1

    def word_span(self, a: int, b: int) -> tuple[int, int]:
        """[a, b)를 같은 줄 안에서 앞뒤 공백까지 넓힌다."""
        ln = self.md.lines[self.line_col(a)[0] - 1]
        s = a
        while s > ln.start and not self.src[s - 1].isspace():
            s -= 1
        e = b
        while e < ln.end and not self.src[e].isspace():
            e += 1
        return s, e

    def line_text(self, line_no: int) -> str:
        ln = self.md.lines[line_no - 1]
        return self.src[ln.start : ln.end]

    def sentence_at(self, offset: int) -> int:
        i = bisect.bisect_right(self._sent_starts, offset) - 1
        if i >= 0 and self.sentences[i].start <= offset < max(self.sentences[i].end, self.sentences[i].start + 1):
            return i
        return -1

    def sentence_text(self, i: int, masked: bool = True) -> str:
        s = self.sentences[i]
        return (self.md.text if masked else self.src)[s.start : s.end]

    def sentence_class(self, i: int) -> str:
        if i not in self._classes:
            self._classes[i] = classify(self.sentence_text(i))
        return self._classes[i]

    def unit_of(self, sentence_index: int) -> Unit:
        return self.units[self.sentences[sentence_index].unit]

    # ---- 구간 판정
    def in_quote(self, a: int, b: int) -> bool:
        return any(qa <= a and b <= qb for qa, qb in self.md.quotes)

    def disabled_for(self, offset: int, rule: str) -> bool:
        for d in self.md.disabled:
            if d.start <= offset < d.end:
                if d.rules is None:
                    return True
                if any(rule == r or rule.startswith(r + ".") for r in d.rules):
                    return True
        return False
