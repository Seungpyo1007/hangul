"""R4 문체.

- 서술문(문단·인용·목록의 문장형 항목)의 문체를 한다체·합니다체·해요체로 나눠 다수와 다른 문장을 표시한다.
  설정 [style] enforce = true나 경로별 문체([style.paths])가 있으면 다수와 상관없이 그 문체를 기준으로 삼는다.
  '~하세요'는 합니다체와 해요체 문서에 함께 쓰므로 다수를 셀 때 빼고, 한다체 문서에서만 표시한다.
- 문장으로 쓴 문단 속 명사형 종결('~함', '완료.')을 표시한다.
- 목록: 같은 깊이 형제 항목이 3개 이상일 때만, 문장형과 개조식이 섞이면 소수 쪽을 표시한다.
- 개조식 문서(gaejosik)는 방향이 반대다. 문단과 목록에 섞인 문장형 끝맺음을 표시하고,
  문체를 강제하면 목록의 문장형 항목을 모두 표시한다.
- 표와 제목은 검사하지 않는다. 끝이 따옴표 안인 문장(UI 문구 인용)도 건너뛴다.
"""

from __future__ import annotations

from collections import Counter, defaultdict

from ..document import Document, Finding
from ..segment import FRAGMENT_FORMS, SENTENCE_FORMS, SEYO, STYLE_NAME, tail

STYLE_CLASS = {"handa": "HANDA", "hapnida": "HAPSYO", "haeyo": "HAEYO"}
BASIS = {"existing": "기존 문장의 문체", "path": "경로별로 정한 문체", "option": "--style로 정한 문체",
         "config": "설정한 기본 문체"}
HINT = {
    ("HANDA", "HAPSYO"): "예: '합니다'→'한다'(동사)·'하다'(형용사), '입니다'→'이다', '있습니다'→'있다'",
    ("HANDA", "HAEYO"): "예: '해요'→'한다', '이에요'→'이다', '있어요'→'있다'",
    ("HANDA", "SEYO"): "예: '확인하세요'→'확인한다', '설정하세요'→'설정한다'",
    ("HAPSYO", "HANDA"): "예: '한다'→'합니다', '이다'→'입니다', '있다'→'있습니다'",
    ("HAPSYO", "HAEYO"): "예: '해요'→'합니다', '이에요'→'입니다'",
    ("HAEYO", "HANDA"): "예: '한다'→'해요', '이다'→'이에요', '있다'→'있어요'",
    ("HAEYO", "HAPSYO"): "예: '합니다'→'해요', '입니다'→'이에요', '있습니다'→'있어요'",
}
NAME = {**STYLE_NAME, "SEYO": "'~세요' 문장"}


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


def _quoted_end(doc: Document, i: int) -> bool:
    core, _ = tail(doc.sentence_text(i))
    end = doc.sentences[i].start + len(core)
    return doc.in_quote(end - 1, end)


def _warn(doc: Document, rule: str, i: int, message: str) -> Finding:
    a, b = _tail_span(doc, i)
    return Finding(rule=rule, level="warning", start=a, end=b, message=message, old=doc.src[a:b])


def check(doc: Document, ctx) -> list[Finding]:
    cfg = ctx.config
    out: list[Finding] = []
    gaejo = cfg.style_default == "gaejosik"
    default = STYLE_CLASS.get(cfg.style_default)

    # ---- 서술문 문체
    counts: Counter[str] = Counter()
    items: list[tuple[int, str]] = []
    for i, s in enumerate(doc.sentences):
        u = doc.units[s.unit]
        if u.kind not in ("para", "quote", "list"):
            continue
        cls = doc.sentence_class(i)
        if cls not in SENTENCE_FORMS or _quoted_end(doc, i):
            continue
        if cls == "HAPSYO" and SEYO.search(tail(doc.sentence_text(i))[0]):
            items.append((i, "SEYO"))
            continue
        counts[cls] += 1
        items.append((i, cls))
    if cfg.style_enforce and default:
        target = default
        basis = BASIS.get(cfg.style_source, BASIS["config"])
    elif counts:
        target = max(counts, key=lambda k: (counts[k], k == default))
        basis = f"문서 다수({counts[target]}문장)"
    else:
        target = None
    for i, cls in items:
        if target is None or cls == target or (cls == "SEYO" and target != "HANDA"):
            continue
        hint = HINT.get((target, cls), "")
        out.append(_warn(doc, "R4.style", i,
                         f"문체 혼용: {basis}는 {NAME[target]}, 이 문장은 {NAME[cls]}. {hint}".rstrip(". ")))

    # ---- 문단 속 끝맺음 섞임: 문장 문단의 명사형 종결, 개조식 문서는 개조식 문단의 문장형 종결
    for ui, idxs in doc.unit_sentences.items():
        u = doc.units[ui]
        if u.kind not in ("para", "quote"):
            continue
        classes = [doc.sentence_class(i) for i in idxs]
        if not gaejo:
            if not any(c in SENTENCE_FORMS for c in classes):
                continue
            for i, c in zip(idxs, classes):
                if c in ("NOMINAL", "NOUNSTOP"):
                    out.append(_warn(doc, "R4.nominal", i,
                                     "문장으로 쓴 문단에 명사형 종결('~함', '완료.')이 섞였다. 문장으로 끝맺는다"))
            continue
        if not any(c in ("NOMINAL", "NOUNSTOP") for c in classes):
            continue
        for i, c in zip(idxs, classes):
            if c in SENTENCE_FORMS and not _quoted_end(doc, i):
                out.append(_warn(doc, "R4.nominal", i,
                                 "개조식 문단에 문장형 끝맺음('~한다', '~합니다')이 섞였다. 명사형('~함', '~해야 함')으로 끝맺는다"))

    # ---- 목록: 문장형·개조식 혼용
    groups: dict[int, list[int]] = defaultdict(list)
    for ui, u in enumerate(doc.units):
        if u.kind == "list" and u.group >= 0:
            groups[u.group].append(ui)
    name = {"sent": "문장형", "frag": "개조식"}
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
        cnt = Counter(k for _, k in kinds)
        if gaejo and cfg.style_enforce:
            basis = BASIS.get(cfg.style_source, BASIS["config"])
            for last, k in kinds:
                if k == "sent" and not _quoted_end(doc, last):
                    out.append(_warn(doc, "R4.list", last, f"{basis}가 개조식이다. 목록 항목을 명사형으로 끝맺는다"))
            continue
        if len(kinds) < 3 or len(cnt) < 2:
            continue
        major = "frag" if gaejo else max(cnt, key=lambda k: (cnt[k], k == kinds[0][1]))
        for last, k in kinds:
            if k != major:
                out.append(_warn(doc, "R4.list", last,
                                 f"같은 목록의 다른 항목 {cnt[major]}개는 {name[major]}이다. 한 가지로 맞춘다"))
    return out
