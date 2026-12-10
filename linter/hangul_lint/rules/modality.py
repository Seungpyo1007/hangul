"""R3 요구 표현.

문장 끝을 형식표와 대조해 요구 수준(필수·금지·권장·비권장·허용·불필요)을 정한다.
부정형을 먼저 본다('하지 않아도 된다'를 '해도 된다'로 잘못 읽지 않게).

- 같은 수준에서 형식이 둘 이상 섞이면 기준 형식이 아닌 쪽을 표시한다.
  기준 형식이 문서에 없으면 가장 많이 쓴 형식으로 맞춘다.
- 한 가지 형식만 써도, 요구사항 절에서는 약한 변형('할 필요가 있다', '요구된다' 등)을 표시한다.
  '해야 한다'와 '하여야 한다'는 둘 다 표준이므로 한 가지만 쓰면 넘어간다.
- '필요하다', '~할 것', '~하도록 한다'는 수준이 분명하지 않다. 요구사항 절에서만 묻는다.
- '할 수 있다'는 허용인지 가능인지 뜻으로만 갈리므로 판정하지 않는다.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass

from ..document import Document, Finding
from ..hangul import OPEN_STEM, RIEUL_FINAL
from ..segment import tail


@dataclass(frozen=True)
class Form:
    id: str
    level: str
    label: str
    rx: re.Pattern


HA = r"(?:한다|합니다|함)"
DOE = r"(?:된다|됩니다|됨)"
ISS = r"(?:있다|있습니다|있음)"
EOP = r"(?:없다|없습니다|없음)"
JOH = r"(?:좋다|좋습니다|좋음)"
O = f"[{OPEN_STEM}]"
L = f"[{RIEUL_FINAL}]"


def _f(fid: str, level: str, label: str, pattern: str) -> Form:
    return Form(fid, level, label, re.compile(pattern + "$"))


# 순서가 중요하다: 앞에서부터 처음 맞는 형식을 쓴다.
# '허용한다', '선택 사항이다'는 시스템 동작·선택 필드를 설명할 때가 더 많아 요구 표현으로 세지 않는다.
FORMS: tuple[Form, ...] = (
    _f("must.anheumyeon", "must", "하지 않으면 안 된다", rf"지\s*않으면\s*안\s*{DOE}"),
    _f("mustnot.haeseoneun", "mustnot", "해서는 안 된다", rf"서는\s*안\s*{DOE}"),
    _f("mustnot.hamyeon", "mustnot", "하면 안 된다", rf"면\s*안\s*{DOE}"),
    _f("mustnot.anhaya", "mustnot", "하지 않아야 한다", rf"지\s*않아야\s*{HA}"),
    _f("mustnot.geumji", "mustnot", "금지한다", r"금지(?:한다|합니다|함|된다|됩니다|됨|이다|입니다|임)"),
    _f("mustnot.mal", "mustnot", "하지 말 것", r"지\s*말\s*것"),
    _f("neednot.anhado", "neednot", "하지 않아도 된다", rf"지\s*않아도\s*{DOE}"),
    _f("neednot.pilyo", "neednot", "할 필요가 없다", rf"{L}\s*필요(?:가|는)\s*{EOP}"),
    _f("shouldnot.joda", "shouldnot", "하지 않는 것이 좋다", rf"지\s*않는\s*(?:것이|게)\s*{JOH}"),
    _f("shouldnot.baramjik", "shouldnot", "바람직하지 않다", r"바람직하지\s*(?:않다|않습니다|않음)"),
    _f("shouldnot.gwonjang", "shouldnot", "권장하지 않는다", r"권장(?:하지|되지)\s*(?:않는다|않습니다|않음)"),
    _f("shouldnot.jiyang", "shouldnot", "지양한다", rf"지양(?:{HA}|해야\s*{HA})"),
    _f("must.haeyaman", "must", "해야만 한다", rf"야만\s*{HA}"),
    _f("must.hayeoya", "must", "하여야 한다", rf"하여야\s*{HA}"),
    _f("must.haeya", "must", "해야 한다", rf"{O}야\s*{HA}"),
    _f("must.pilyo", "must", "할 필요가 있다", rf"{L}\s*필요가\s*{ISS}"),
    _f("must.pilsu", "must", "필수이다", r"(?:필수(?:이다|다|입니다|임)|(?<=[은는이가]\s)필수)"),  # 표 칸·'수준: 필수' 같은 라벨은 뺀다
    _f("must.yogu", "must", "요구된다", rf"요구{DOE}"),
    _f("should.joda", "should", "하는 것이 좋다", rf"는\s*것이\s*{JOH}"),
    _f("should.ge", "should", "하는 게 좋다", rf"는\s*게\s*{JOH}"),
    _f("should.gwonjang", "should", "권장한다", rf"권장(?:{HA}|{DOE})"),
    _f("should.baramjik", "should", "바람직하다", r"바람직(?:하다|합니다|함)"),
    _f("should.pyeon", "should", "하는 편이 좋다", r"는\s*편이\s*(?:좋다|낫다|좋습니다|낫습니다|좋음|나음)"),
    _f("may.haedo", "may", "해도 된다", rf"{O}도\s*(?:{DOE}|{JOH})"),
    _f("may.mubang", "may", "해도 무방하다", r"도\s*무방(?:하다|합니다|함)"),
    _f("can.su", "can", "할 수 있다", rf"수\s*{ISS}"),
    _f("amb.pilyohada", "amb", "필요하다", r"필요(?:하다|합니다|함)"),
    _f("amb.geot", "amb", "할 것", rf"{L}\s*것"),
    _f("amb.dorok", "amb", "하도록 한다", rf"도록\s*{HA}"),
)
FORM_BY_ID = {f.id: f for f in FORMS}

LEVEL_NAME = {
    "must": "필수",
    "mustnot": "금지",
    "should": "권장",
    "shouldnot": "비권장",
    "may": "허용",
    "neednot": "불필요",
}
CANON = {
    "mustnot": "mustnot.haeseoneun",
    "should": "should.joda",
    "shouldnot": "shouldnot.joda",
    "may": "may.haedo",
    "neednot": "neednot.anhado",
}
# 한 가지 형식만 써도 요구사항 절에서 넘어가는 형식(둘 다 표준인 짝)
CONSISTENT_OK = {"must.haeya", "must.hayeoya"}

REQ_HEADING = re.compile(
    r"요구|요건|규칙|제약|정책|수용\s*기준|인수\s*조건|requirement|acceptance|constraint", re.IGNORECASE
)
REQ_ID = re.compile(r"(?<![A-Za-z])(?:REQ|FR|NFR|SR|NF|US|AC)[-_]?\d+")


def canonical_ids(cfg) -> dict[str, str]:
    out = dict(CANON)
    out["must"] = "must.hayeoya" if cfg.modality_form == "hayeoya" else "must.haeya"
    return out


_NOUN_IHA = re.compile(r"(?:^|[^가-힣])이$")


def sentence_forms(doc: Document) -> dict[int, tuple[Form, int, int]]:
    """문장 번호 → (형식, 일치 시작, 문장 본문 끝). 위치는 원문 기준."""
    if "modality" in doc.cache:
        return doc.cache["modality"]
    res: dict[int, tuple[Form, int, int]] = {}
    for i, s in enumerate(doc.sentences):
        u = doc.units[s.unit]
        if u.kind == "heading":
            continue
        if doc.sentence_class(i) in ("QUESTION", "LABEL", "EMPTY", "OTHER"):
            continue
        core, _ = tail(doc.sentence_text(i))
        for f in FORMS:
            m = f.rx.search(core)
            if m:
                if f.id == "must.hayeoya" and _NOUN_IHA.search(core[: m.start()]):
                    f = FORM_BY_ID["must.haeya"]  # '300ms 이하여야 한다' = 명사 '이하' + '이어야'
                res[i] = (f, s.start + m.start(), s.start + len(core))
                break
    doc.cache["modality"] = res
    return res


def in_requirement_scope(doc: Document, i: int) -> bool:
    u = doc.unit_of(i)
    if any(REQ_HEADING.search(t) for t in u.sections):
        return True
    if REQ_ID.search(doc.src[u.start : u.end]):
        return True
    return bool(REQ_ID.search(doc.line_text(u.line)))


def _word_start(doc: Document, pos: int, floor: int) -> int:
    while pos > floor and not doc.src[pos - 1].isspace():
        pos -= 1
    return pos


# ------------------------------------------------------------------ 제안
_TAILS = {
    "must.haeya": ("해야 한다", "해야 합니다", "해야 함"),
    "must.hayeoya": ("하여야 한다", "하여야 합니다", "하여야 함"),
    "mustnot.haeseoneun": ("해서는 안 된다", "해서는 안 됩니다", "해서는 안 됨"),
    "should.joda": ("하는 것이 좋다", "하는 것이 좋습니다", "하는 것이 좋음"),
    "shouldnot.joda": ("하지 않는 것이 좋다", "하지 않는 것이 좋습니다", "하지 않는 것이 좋음"),
    "may.haedo": ("해도 된다", "해도 됩니다", "해도 됨"),
    "neednot.anhado": ("하지 않아도 된다", "하지 않아도 됩니다", "하지 않아도 됨"),
}
# 하다 동사에서 어근을 뽑는 식(형식별)
_STEM = {
    "must.haeya": r"(.*)해야\s*\S+",
    "must.hayeoya": r"(.*)하여야\s*\S+",
    "must.haeyaman": r"(.*)해야만\s*\S+",
    "must.pilyo": r"(.*)할\s*필요가\s*\S+",
    "must.anheumyeon": r"(.*)하지\s*않으면\s*안\s*\S+",
    "mustnot.hamyeon": r"(.*)하면\s*안\s*\S+",
    "mustnot.anhaya": r"(.*)하지\s*않아야\s*\S+",
    "should.gwonjang": r"(.*)하기를\s*권장\S+",
    "neednot.pilyo": r"(.*)할\s*필요(?:가|는)\s*\S+",
    "should.ge": r"(.*)하는\s*게\s*\S+",
    "may.mubang": r"(.*)해도\s*무방\S+",
}


def _politeness(fragment: str) -> int:
    if fragment.endswith("니다"):
        return 1
    if fragment[-1:] in ("함", "됨", "음", "임"):
        return 2
    return 0


def suggest(fragment: str, from_id: str, to_id: str) -> str | None:
    if to_id not in _TAILS:
        return None
    pol = _politeness(fragment)
    # 하다 동사가 아니어도 되는 단순 치환
    if from_id == "must.haeyaman" and to_id == "must.haeya":
        return re.sub(r"야만(\s*)", r"야\1", fragment, count=1)
    if from_id == "should.ge" and to_id == "should.joda":
        return re.sub(r"는\s*게(\s*)", r"는 것이\1", fragment, count=1)
    if from_id == "may.mubang" and to_id == "may.haedo":
        return re.sub(r"도\s*무방\S+$", "도 " + ("된다", "됩니다", "됨")[pol], fragment)
    rx = _STEM.get(from_id)
    if not rx:
        return None
    m = re.fullmatch(rx, fragment)
    if not m:
        return None
    return m.group(1) + _TAILS[to_id][pol]


# ------------------------------------------------------------------ 검사
def check(doc: Document, ctx) -> list[Finding]:
    forms = sentence_forms(doc)
    canon = canonical_ids(ctx.config)
    by_level: dict[str, list[tuple[int, Form, int, int]]] = defaultdict(list)
    for i, (f, pos, end) in sorted(forms.items()):
        by_level[f.level].append((i, f, pos, end))

    out: list[Finding] = []
    for level, items in by_level.items():
        if level == "can":
            continue
        if level == "amb":
            for i, f, pos, end in items:
                if not in_requirement_scope(doc, i):
                    continue
                a = _word_start(doc, pos, doc.sentences[i].start)
                out.append(
                    Finding(
                        rule="R3.ambiguous",
                        level="warning",
                        start=a,
                        end=end,
                        message=f"요구 수준이 분명하지 않은 표현 '{f.label}'. 필수면 '해야 한다', 권장이면 '하는 것이 좋다'로 쓴다",
                        old=doc.src[a:end],
                    )
                )
            continue
        counts = Counter(f.id for _, f, _, _ in items)
        c = canon[level]
        if len(counts) >= 2:
            target = c if c in counts else max(counts, key=lambda k: (counts[k], k == c))
            flagged = [(i, f, pos, end) for i, f, pos, end in items if f.id != target]
            why = "혼용"
        else:
            (only,) = counts
            if only == c or only in CONSISTENT_OK:
                continue
            target = c
            flagged = [(i, f, pos, end) for i, f, pos, end in items if in_requirement_scope(doc, i)]
            why = "요구사항 절"
        tlabel = FORM_BY_ID[target].label
        for i, f, pos, end in flagged:
            a = _word_start(doc, pos, doc.sentences[i].start)
            old = doc.src[a:end]
            new = suggest(old, f.id, target)
            out.append(
                Finding(
                    rule="R3.mixed",
                    level="warning",
                    start=a,
                    end=end,
                    message=f"{LEVEL_NAME[level]} 표현 {why}: '{tlabel}' 형식으로 통일한다",
                    old=old,
                    new=new,
                    fixable=new is not None,
                )
            )
        if len(counts) >= 2:
            parts = " / ".join(f"{FORM_BY_ID[k].label} {n}" for k, n in counts.most_common())
            out.append(
                Finding(
                    rule="R3.summary",
                    level="warning",
                    start=0,
                    end=0,
                    scope="doc",
                    message=f"{LEVEL_NAME[level]} {len(counts)}형식 혼용: {parts}",
                    old="",
                )
            )
    return out
