"""R7 애매한 요구어.

필수·금지·권장·비권장 문장(그리고 수준이 모호한 '~할 것' 등) 안에서 검증할 수 없는 말을 표시한다.
기준: INCOSE 요구사항 작성 지침, ISO/IEC/IEEE 29148의 피해야 할 말(적절히, 충분히, 빠르게 …).
수치로 풀 수 있는 말(빠르게, 충분히 …)은 같은 문장에 숫자가 있으면 이미 기준을 밝힌 것으로 보고 넘어간다.
문서당 최대 3건만 보고한다.
"""

from __future__ import annotations

import re

from ..document import Document, Finding
from .modality import sentence_forms

MAX_PER_DOC = 3
LEVELS = {"must", "mustnot", "should", "shouldnot", "amb"}

# (표현, 숫자가 있으면 넘어가는지)
VAGUE: tuple[tuple[str, bool], ...] = (
    ("적절히", False), ("적절하게", False), ("적절한", False), ("적당히", False), ("적당한", False),
    ("충분히", True), ("충분한", True),
    ("빠르게", True), ("빠른", True), ("신속히", True), ("신속하게", True), ("즉각적으로", True),
    ("가능한 한", True), ("가능한 빨리", True), ("최대한", True), ("가급적", False), ("되도록", False),
    ("원활하게", False), ("원활히", False), ("원활한", False),
    ("효율적으로", True), ("효율적인", True),
    ("유연하게", False), ("유연한", False),
    ("안정적으로", True), ("안정적인", True),
    ("필요 시", False), ("필요시", False), ("필요에 따라", False), ("상황에 따라", False), ("경우에 따라", False),
    ("등등", False), ("기타 등", False),
    ("대부분", True), ("상당히", True), ("다소", True), ("약간", True), ("어느 정도", True),
    ("사용자 친화적", False), ("직관적", False), ("간편하게", False), ("쉽게", False),
    ("합리적인", False), ("합리적으로", False),
    ("적시에", True), ("높은 성능", True), ("고성능", True),
    ("최적화", True), ("최소화", True), ("최대화", True),
)
_RX = [
    (re.compile(r"(?<![가-힣])" + re.escape(w).replace(r"\ ", r"\s+")), w, q)
    for w, q in sorted(VAGUE, key=lambda x: -len(x[0]))
]
_DIGIT = re.compile(r"\d")


def check(doc: Document, ctx) -> list[Finding]:
    forms = sentence_forms(doc)
    out: list[Finding] = []
    for i in sorted(forms):
        f = forms[i][0]
        if f.level not in LEVELS:
            continue
        s = doc.sentences[i]
        seg = doc.text[s.start : s.end]
        has_num = bool(_DIGIT.search(doc.src[s.start : s.end]))
        taken: list[tuple[int, int]] = []
        for rx, word, quantifiable in _RX:
            if quantifiable and has_num:
                continue
            for m in rx.finditer(seg):
                a, b = s.start + m.start(), s.start + m.end()
                if any(a < y and x < b for x, y in taken):
                    continue
                taken.append((a, b))
                out.append(
                    Finding(
                        rule="R7.vague",
                        level="warning",
                        start=a,
                        end=b,
                        message=f"검증할 수 없는 표현 '{word}'. 기준(수치·조건)을 밝힌다",
                        old=doc.src[a:b],
                    )
                )
    out.sort(key=lambda x: x.start)
    return out[:MAX_PER_DOC]
