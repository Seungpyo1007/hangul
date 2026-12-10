"""R4 문체.

- 서술문(문단·인용·목록의 문장형 항목)의 문체를 한다체·합니다체·해요체로 나눠 다수와 다른 문장을 표시한다.
  설정 [style] enforce = true면 다수와 상관없이 기본 문체를 기준으로 삼는다.
- 문장으로 쓴 문단 속 명사형 종결('~함', '완료.')을 표시한다.
- 목록: 같은 깊이 형제 항목이 3개 이상일 때만, 문장형과 개조식이 섞이면 소수 쪽을 표시한다.
- 표와 제목은 검사하지 않는다. 끝이 따옴표 안인 문장(UI 문구 인용)도 건너뛴다.
"""

from __future__ import annotations

from collections import Counter, defaultdict

from ..document import Document, Finding
from ..segment import FRAGMENT_FORMS, SENTENCE_FORMS, STYLE_NAME, tail

HINT = {
    ("HANDA", "HAPSYO"): "예: '합니다'→'한다'(동사)·'하다'(형용사), '입니다'→'이다', '있습니다'→'있다'",
    ("HANDA", "HAEYO"): "예: '해요'→'한다', '이에요'→'이다', '있어요'→'있다'",
    ("HAPSYO", "HANDA"): "예: '한다'→'합니다', '이다'→'입니다', '있다'→'있습니다'",
    ("HAPSYO", "HAEYO"): "예: '해요'→'합니다', '이에요'→'입니다'",
}


def _tail_span(doc: Document, i: int, words: int = 2) -> tuple[int, int]:
    """문장 본문의 마지막 몇 어절 위치."""
    s = doc.sentences[i]
    core, _ = tail(doc.sentence_text(i))
    end = s.start + len(core)
    a = end
    seen = 0
    while a > s.start:
        if doc.src[a - 1].isspace():
            seen += 1
            if seen >= words:
                break
            while a > s.start and doc.src[a - 1].isspace():
                a -= 1
            continue
        a -= 1
    return a, end


def check(doc: Document, ctx) -> list[Finding]:
    cfg = ctx.config
    out: list[Finding] = []

    # ---- 서술문 문체
    counts: Counter[str] = Counter()
    items: list[tuple[int, str]] = []
    for i, s in enumerate(doc.sentences):
        u = doc.units[s.unit]
        if u.kind not in ("para", "quote", "list"):
            continue
        cls = doc.sentence_class(i)
        if cls not in SENTENCE_FORMS:
            continue
        core, _ = tail(doc.sentence_text(i))
        end = s.start + len(core)
        if doc.in_quote(end - 1, end):
            continue
        counts[cls] += 1
        items.append((i, cls))
    default = "HAPSYO" if cfg.style_default == "hapnida" else "HANDA"
    if counts:
        target = default if cfg.style_enforce else max(counts, key=lambda k: (counts[k], k == default))
        for i, cls in items:
            if cls == target:
                continue
            a, b = _tail_span(doc, i)
            if not cfg.style_enforce:
                basis = f"문서 다수({counts[target]}문장)"
            elif cfg.style_source == "existing":
                basis = "기존 문장의 문체"
            else:
                basis = "설정한 기본 문체"
            hint = HINT.get((target, cls), "")
            out.append(
                Finding(
                    rule="R4.style",
                    level="warning",
                    start=a,
                    end=b,
                    message=f"문체 혼용: {basis}는 {STYLE_NAME[target]}, 이 문장은 {STYLE_NAME[cls]}. {hint}".rstrip(". "),
                    old=doc.src[a:b],
                )
            )

    # ---- 문장으로 쓴 문단 속 명사형 종결
    for ui, idxs in doc.unit_sentences.items():
        u = doc.units[ui]
        if u.kind not in ("para", "quote"):
            continue
        classes = [doc.sentence_class(i) for i in idxs]
        if not any(c in SENTENCE_FORMS for c in classes):
            continue
        for i, c in zip(idxs, classes):
            if c not in ("NOMINAL", "NOUNSTOP"):
                continue
            a, b = _tail_span(doc, i)
            out.append(
                Finding(
                    rule="R4.nominal",
                    level="warning",
                    start=a,
                    end=b,
                    message="문장으로 쓴 문단에 명사형 종결('~함', '완료.')이 섞였다. 문장으로 끝맺는다",
                    old=doc.src[a:b],
                )
            )

    # ---- 목록: 문장형·개조식 혼용
    groups: dict[int, list[int]] = defaultdict(list)
    for ui, u in enumerate(doc.units):
        if u.kind == "list" and u.group >= 0:
            groups[u.group].append(ui)
    for uis in groups.values():
        kinds: list[tuple[int, str]] = []
        for ui in uis:
            idxs = doc.unit_sentences.get(ui)
            if not idxs:
                continue
            # 항목 안에 완결된 문장이 하나라도 있으면 문장형이다('~해결한다. → 채택.'은 문장형)
            full = [i for i in idxs if doc.sentence_class(i) in SENTENCE_FORMS]
            last = idxs[-1]
            if full:
                kinds.append((full[-1], "sent"))
            elif doc.sentence_class(last) in FRAGMENT_FORMS:
                kinds.append((last, "frag"))
        if len(kinds) < 3:
            continue
        cnt = Counter(k for _, k in kinds)
        if len(cnt) < 2:
            continue
        major = max(cnt, key=lambda k: (cnt[k], k == kinds[0][1]))
        name = {"sent": "문장형", "frag": "개조식"}
        for last, k in kinds:
            if k == major:
                continue
            a, b = _tail_span(doc, last)
            out.append(
                Finding(
                    rule="R4.list",
                    level="warning",
                    start=a,
                    end=b,
                    message=f"같은 목록의 다른 항목 {cnt[major]}개는 {name[major]}이다. 한 가지로 맞춘다",
                    old=doc.src[a:b],
                )
            )
    return out
