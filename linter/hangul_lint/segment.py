"""검사 단위(문단·목록 항목·표 칸·제목)와 문장을 나누고 문장 끝말을 분류한다."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .hangul import is_syllable
from .markdown import CODE, MASK, MaskedDoc


@dataclass
class Unit:
    kind: str  # para | quote | list | table | heading
    start: int
    end: int
    line: int  # 첫 줄 번호(1부터)
    indent: int = 0
    group: int = -1  # 목록 형제 묶음 번호
    parent: int = -1  # 상위 목록 항목의 단위 번호
    sections: tuple[str, ...] = ()  # 위 제목들(바깥부터)

    @property
    def section(self) -> str:
        return self.sections[-1] if self.sections else ""


@dataclass
class Sentence:
    start: int
    end: int
    unit: int


# ---------------------------------------------------------------- 단위 만들기
def build_units(md: MaskedDoc) -> list[Unit]:
    text, src = md.text, md.src
    units: list[Unit] = []
    heads: list[tuple[int, str]] = []  # (수준, 제목)
    sections: tuple[str, ...] = ()
    lines = md.lines
    i, n = 0, len(lines)
    while i < n:
        ln = lines[i]
        k = ln.kind
        if k in ("para", "quote"):
            j = i
            while j + 1 < n and lines[j + 1].kind == k:
                j += 1
            start = ln.content_start if k == "quote" and ln.content_start else ln.start
            units.append(Unit(k, start, lines[j].end, ln.no, sections=sections))
            i = j + 1
            continue
        if k == "list":
            j = i
            while j + 1 < n and lines[j + 1].kind == "listcont" and lines[j + 1].item == i:
                j += 1
            units.append(Unit("list", ln.content_start, lines[j].end, ln.no, indent=ln.indent, sections=sections))
            i = j + 1
            continue
        if k == "listcont":  # 앞 항목을 찾지 못한 이어짐 줄은 문단으로 본다
            units.append(Unit("para", ln.start, ln.end, ln.no, sections=sections))
            i += 1
            continue
        if k == "heading":
            title = src[ln.content_start : ln.end].strip().rstrip("#").strip()
            level = ln.level or 1
            while heads and heads[-1][0] >= level:
                heads.pop()
            units.append(Unit("heading", ln.content_start, ln.end, ln.no, sections=tuple(t for _, t in heads)))
            heads.append((level, title))
            sections = tuple(t for _, t in heads)
            i += 1
            continue
        if k == "table":
            for a, b in _table_cells(text, ln.start, ln.end):
                units.append(Unit("table", a, b, ln.no, sections=sections))
            i += 1
            continue
        i += 1
    _group_lists(md, units)
    return units


def _table_cells(text: str, a: int, b: int) -> list[tuple[int, int]]:
    cells, start = [], a
    i = a
    while i < b:
        if text[i] == "|" and (i == a or text[i - 1] != "\\"):
            cells.append((start, i))
            start = i + 1
        i += 1
    cells.append((start, b))
    out = []
    for s, e in cells:
        seg = text[s:e]
        if not seg.strip():
            continue
        lead = len(seg) - len(seg.lstrip())
        trail = len(seg) - len(seg.rstrip())
        out.append((s + lead, e - trail))
    return out


def _group_lists(md: MaskedDoc, units: list[Unit]) -> None:
    """목록 항목을 형제 묶음으로 나눈다. 목록이 아닌 단위가 끼면 묶음을 끊는다."""
    stack: list[tuple[int, int, int]] = []  # (들여쓰기, 묶음 번호, 단위 번호)
    next_group = 0
    for idx, u in enumerate(units):
        if u.kind != "list":
            if u.kind in ("para", "heading", "table", "quote"):
                stack.clear()
            continue
        while stack and stack[-1][0] > u.indent + 1:
            stack.pop()
        if stack and abs(stack[-1][0] - u.indent) <= 1:
            g = stack[-1][1]
            u.group = g
            u.parent = units[stack[-1][2]].parent
            stack[-1] = (u.indent, g, idx)
        elif stack and stack[-1][0] < u.indent:
            u.group = next_group
            u.parent = stack[-1][2]
            next_group += 1
            stack.append((u.indent, u.group, idx))
        else:
            u.group = next_group
            next_group += 1
            stack.append((u.indent, u.group, idx))


# ---------------------------------------------------------------- 문장 나누기
_ABBREV = re.compile(r"\b(?:e\.g|i\.e|etc|vs|cf|Fig|No|approx|Mr|Dr|Inc|Ltd|ex)\.", re.IGNORECASE)
_DECIMAL = re.compile(r"(?<=\d)\.(?=\d)")
_SPLIT = re.compile(r"(?<=[.!?…])[\"”’」』)\]]*\s+|(?<=[다요죠])[ \t]*\n\s*")


def split_sentences(md: MaskedDoc, units: list[Unit]) -> list[Sentence]:
    out: list[Sentence] = []
    for ui, u in enumerate(units):
        seg = md.text[u.start : u.end]
        prot = _DECIMAL.sub("․", seg)
        prot = _ABBREV.sub(lambda m: m.group(0)[:-1] + "․", prot)
        depth = _paren_depths(prot)
        pos = 0
        for m in _SPLIT.finditer(prot):
            if depth[m.start()] > 0:
                continue
            _emit(out, seg, u.start, pos, m.start() + len(m.group(0).rstrip()), ui)
            pos = m.end()
        _emit(out, seg, u.start, pos, len(seg), ui)
    return out


def _paren_depths(seg: str) -> list[int]:
    """각 위치에서 열려 있는 괄호 수. 짝이 맞는 괄호만 센다(':(' 같은 외짝은 무시)."""
    diff = [0] * (len(seg) + 1)
    stack: list[int] = []
    for i, ch in enumerate(seg):
        if ch == "(":
            stack.append(i)
        elif ch == ")" and stack:
            o = stack.pop()
            diff[o + 1] += 1
            diff[i + 1] -= 1
    out, d = [], 0
    for x in diff:
        d += x
        out.append(d)
    return out


def _emit(out: list[Sentence], seg: str, base: int, a: int, b: int, ui: int) -> None:
    piece = seg[a:b]
    if not piece.strip() or set(piece.strip()) <= {MASK, CODE, " "}:
        return
    lead = len(piece) - len(piece.lstrip())
    trail = len(piece) - len(piece.rstrip())
    out.append(Sentence(base + a + lead, base + b - trail, ui))


# ---------------------------------------------------------------- 끝말 분류
_B_FINAL = "".join(chr(0xAC00 + c) for c in range(11172) if c % 28 == 17)  # ㅂ 받침 음절(합·됩·습…)
HAPSYO = re.compile(rf"(?:[{_B_FINAL}](?:니다|니까|시다)|십시오|시오|세요)$")  # '아니다'는 제외, '하세요'·'합시다'는 포함
SEYO = re.compile(r"세요$")  # 합니다체와 해요체 문서에 함께 쓰는 '~하세요'
HAEYO = re.compile(r"(?:(?<![필중개수주소강동풍])요|죠)$")
# 한다체의 청유·명령: '살펴보자', '참고하라'. '사용자', '참가자' 같은 명사와 겹치지 않는 어간만 둔다.
PROPOSE = re.compile(
    r"(?:하|되|보|두|쓰|넣|읽|알|걸|살|찾|들|받|않|있|르|펴|열|닫|켜|끄|막|빼|꾸|우|추|키|놓|붙|잡|묶|말|늘|풀|밀|끌|돌|루|누|지)자$"
    r"|(?:하|보|되|두|쓰|말)라$"
)
NOMINAL = re.compile(r"(?:함|됨|임|음|것|짐|씀)$")
NOMINAL_EXCEPT = (
    "다음", "처음", "마음", "소음", "발음", "녹음", "얼음", "모음", "이음", "걸음", "울음",
    "웃음", "믿음", "물음", "죽음", "묶음", "고음", "저음", "화음", "잡음", "게임", "프레임",
    "타임", "네임", "패러다임", "보관함", "수신함", "발신함", "편지함", "우편함", "사물함",
)
_QUOTES = set("\"'”’」』》〉*_~`⁠" + MASK)
_TERMS = ".!?…:;"
_FOOTNOTE_TAIL = re.compile(r"\[\^[^\]]+\]$")
_LINK_ONLY = re.compile(r"^[\s\"'“‘(]*\[[^\]]*\][\s.,;:)!?]*$")

SENTENCE_FORMS = {"HANDA", "HAPSYO", "HAEYO"}
FRAGMENT_FORMS = {"NOMINAL", "NOUNSTOP", "FRAGMENT"}
STYLE_NAME = {"HANDA": "한다체", "HAPSYO": "합니다체", "HAEYO": "해요체"}


def _open_paren(t: str) -> int:
    """t 끝의 ')'와 짝인 '(' 위치. 없으면 -1."""
    depth = 0
    for j in range(len(t) - 1, -1, -1):
        if t[j] == ")":
            depth += 1
        elif t[j] == "(":
            depth -= 1
            if depth == 0:
                return j
    return -1


def tail(text: str) -> tuple[str, str]:
    """문장 끝의 문장부호·닫는 기호·짧은 괄호 풀이를 떼어 (본문, 끝 문장부호)를 돌려준다.

    본문은 text의 앞부분이다(오른쪽만 자른다). 문장부호가 없으면 ''.
    """
    t = text
    term = ""
    for _ in range(12):
        t = t.rstrip()
        if not t:
            break
        if t.endswith(")"):
            j = _open_paren(t)
            if j > 0:
                t = t[:j]
                continue
        m = _FOOTNOTE_TAIL.search(t)
        if m:
            t = t[: m.start()]
            continue
        ch = t[-1]
        if ch in _QUOTES:
            t = t[:-1]
            continue
        if ch in _TERMS:
            if not term:
                term = ch
            t = t[:-1]
            continue
        if ch in ")]":  # 짝이 없는 닫는 괄호
            t = t[:-1]
            continue
        break
    return t, term


def classify(text: str) -> str:
    if text.lstrip().startswith("(") or _LINK_ONLY.match(text):
        return "OTHER"  # 괄호 안 덧붙임, 링크만 있는 문장
    core, term = tail(text)
    if term == ":":
        return "LABEL"
    if term == "?":
        return "QUESTION"
    if not core:
        return "EMPTY"
    if not is_syllable(core[-1]):
        return "OTHER"
    if HAPSYO.search(core):
        return "HAPSYO"
    if HAEYO.search(core):
        return "HAEYO"
    if core.endswith("다") or PROPOSE.search(core):
        return "HANDA"
    if NOMINAL.search(core):
        last_word = re.split(r"\s+", core)[-1]
        if not last_word.endswith(NOMINAL_EXCEPT) and last_word != "짐":
            return "NOMINAL"
    if term in (".", "!", "…"):
        return "NOUNSTOP"
    return "FRAGMENT"
