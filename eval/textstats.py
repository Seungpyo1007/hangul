#!/usr/bin/env python3
"""문서 지표: 검사기 규칙과 따로 문장의 특성을 잰다(사례 연구용).

  python3 eval/textstats.py file docs/설계.md
  python3 eval/textstats.py compare eval/runs/<실행 ID> --pair claude-base:claude-skill

모든 지표는 hangul_lint의 문서 분석(Document)으로 잰다. 코드와 URL은 가린 글(doc.text)에서 세므로 지표에 들어가지 않는다.
따옴표로 감싼 예시('초안 (Draft)' 같은 것)는 글쓴이의 표현이 아니라서 뺀다.

범위
- 본문(문단·목록·인용)만 센다. 제목과 표 칸은 뺀다(표 칸에는 자료형 이름 같은 영어 낱말이 많다).
- 요구 표현만 검사기 R3과 같은 범위(제목 제외, 표 칸 포함)로 센다.
- 병기는 영어와 한국어 짝이 같을 때만 반복으로 센다. 'URL (운영)', 'URL (스테이징)'은 반복이 아니다.

지표마다 근거를 METRICS의 kind로 밝힌다.
- lint: 검사기가 직접 잡는다. 플러그인 조건은 같은 검사기로 스스로 고치므로 순환이다.
- skill: 스킬 규칙에는 있지만 검사기는 잡지 않는다(또는 일부만 잡는다).
- neutral: 스킬도 검사기도 다루지 않는다.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "linter"))

from hangul_lint.config import Config  # noqa: E402
from hangul_lint.engine import lint_text  # noqa: E402
from hangul_lint.hangul import count_syllables  # noqa: E402
from hangul_lint.rules.modality import in_requirement_scope, sentence_forms  # noqa: E402

PROSE = {"para", "list", "quote"}
SENT = {"HANDA", "HAPSYO", "HAEYO"}
NOUNISH = {"NOMINAL", "NOUNSTOP", "FRAGMENT"}
CODE = ""  # 가린 글에서 인라인 코드 자리

LATIN = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z][A-Za-z0-9]*(?:['\-][A-Za-z0-9]+)*")
VERSION = re.compile(r"v\d+(?:\.\d+)*")
ACRONYM = re.compile(r"[A-Z0-9]+s?")
PHRASE = re.compile(r"(?<![A-Za-z0-9_\-])[A-Za-z][A-Za-z0-9\-]*(?: [A-Za-z][A-Za-z0-9\-]*)+")
GLOSS_KO_EN = re.compile(r"([가-힣]+)\s*\(\s*([A-Za-z][A-Za-z0-9 .\-/&]*?)\s*\)")
GLOSS_EN_KO = re.compile(r"([A-Za-z][A-Za-z0-9.\-]*)\s*\(\s*([가-힣][가-힣 ]*?)\s*\)")
WORDISH = f"가-힣A-Za-z0-9{CODE}"
PAREN_SPACED = re.compile(rf"(?<=[{WORDISH}])[ \t]+\(")
PAREN_ATTACHED = re.compile(rf"(?<=[{WORDISH}])\(")
ARROW = re.compile(r"→|⇒|->|=>")

# 번역투 표지(휴리스틱). '수행된다', '이루어진다', '에 있어서'는 스킬이 피하라고 한다.
TR_MARKERS = {
    "에 의해": r"에\s*의해",
    "을/를 통해": rf"(?<=[{WORDISH}])[을를]\s*통해",
    "수행": r"수행(?=[하되한된할될함됨해돼])",
    "이루어지": r"이루어(?=[지진질짐져])",
    "진행": r"진행(?=[하되한된할될함됨해돼])",
    "에 있어": r"에\s*있어(?:서)?(?![가-힣])",
}
TR_RX = {k: re.compile(v) for k, v in TR_MARKERS.items()}

_EN = "(?<![A-Za-z\\-]){}(?![A-Za-z])"
DEFAULT_TERMS = {
    "검사기": {"검사기": "검사기", "린터": "린터", "linter": _EN.format("[Ll]int(?:er)?s?")},
    "훅": {"훅": "훅", "hook": _EN.format("[Hh]ooks?")},
    "규칙": {"규칙": "규칙", "룰": "룰", "rule": _EN.format("[Rr]ules?")},
    "저장소": {"저장소": "저장소", "리포지터리": "리포지[터토]리", "레포": "레포",
              "repo": _EN.format("[Rr]epo(?:sitory|sitories)?s?")},
    "명령": {"명령": "명령", "커맨드": "커맨드", "command": _EN.format("[Cc]ommands?")},
    "스킬": {"스킬": "스킬", "skill": _EN.format("[Ss]kills?")},
    "설정": {"설정": "설정", "컨피그": "컨피그", "config": _EN.format("[Cc]onfig(?:uration)?s?")},
}


def _units(doc, kinds):
    for u in doc.units:
        if u.kind in kinds:
            yield u.start, doc.text[u.start : u.end]


def _rate(n: float, d: float, per: float) -> float | None:
    return round(n / d * per, 2) if d else None


def analyze(text: str, terms: dict | None = None, marks: bool = False) -> dict:
    """문서 하나의 지표. marks=True면 강조할 구간(원문 위치)도 돌려준다."""
    terms = terms or DEFAULT_TERMS
    res = lint_text(text, None, Config(), "full")
    doc = res.doc
    syl = count_syllables(doc.text)
    out_marks: list[dict] = []

    def mark(a, b, kind, label, **kw):
        if marks:
            out_marks.append({"start": a, "end": b, "kind": kind, "label": label, **kw})

    def outside(a, b) -> bool:
        return not doc.in_quote(a, b)

    eojeol = 0
    en: Counter = Counter()
    lower_words: Counter = Counter()
    phrases = 0
    glosses: Counter = Counter()
    paren: Counter = Counter()
    tr: Counter = Counter()
    term_spans: dict[tuple[str, str], list[tuple[int, int]]] = defaultdict(list)
    term_rx = {(c, v): re.compile(rx) for c, vs in terms.items() for v, rx in vs.items()}

    for base, seg in _units(doc, PROSE):
        eojeol += sum(1 for w in seg.split() if re.search(r"[가-힣A-Za-z0-9]", w))
        for m in LATIN.finditer(seg):
            tok, a, b = m.group(), base + m.start(), base + m.end()
            if len(tok) < 2 or VERSION.fullmatch(tok) or not outside(a, b):
                continue
            if ACRONYM.fullmatch(tok):
                cat = "acronym"
            elif tok[0].isupper():
                cat = "capital"
            else:
                cat = "lower"
                lower_words[tok.lower()] += 1
            en[cat] += 1
            mark(a, b, "en", cat)
        phrases += sum(1 for m in PHRASE.finditer(seg) if outside(base + m.start(), base + m.end()))
        for rx, g in ((GLOSS_KO_EN, 2), (GLOSS_EN_KO, 1)):
            for m in rx.finditer(seg):
                a, b = base + m.start(), base + m.end()
                eng, kor = m.group(g).strip(), m.group(3 - g).strip()
                if VERSION.fullmatch(eng) or not outside(a, b):
                    continue
                key = f"{kor}({eng.lower()})"
                glosses[key] += 1
                mark(a, b, "gloss", key, repeat=glosses[key] > 1)
        for m in PAREN_SPACED.finditer(seg):
            a = base + m.end() - 1
            if outside(a, a + 1):
                paren["spaced"] += 1
                mark(base + m.start(), a + 1, "paren", "spaced")
        paren["attached"] += sum(1 for m in PAREN_ATTACHED.finditer(seg)
                                 if outside(base + m.start(), base + m.end()))
        for name, rx in TR_RX.items():
            for m in rx.finditer(seg):
                a, b = base + m.start(), base + m.end()
                if outside(a, b):
                    tr[name] += 1
                    mark(a, b, "tr", name)
        for (c, v), rx in term_rx.items():
            for m in rx.finditer(seg):
                a, b = base + m.start(), base + m.end()
                if outside(a, b):
                    term_spans[(c, v)].append((a, b))

    # 용어: 개념마다 가장 많이 쓴 말 말고 다른 말을 쓴 횟수
    term_counts: dict[str, dict[str, int]] = {}
    minority = 0
    mixed_terms = []
    for c, vs in terms.items():
        cnt = {v: len(term_spans[(c, v)]) for v in vs if term_spans[(c, v)]}
        if not cnt:
            continue
        term_counts[c] = cnt
        if len(cnt) > 1:
            mixed_terms.append(c)
            top = max(cnt, key=lambda v: (cnt[v], -list(vs).index(v)))
            for v in cnt:
                if v != top:
                    minority += cnt[v]
                    for a, b in term_spans[(c, v)]:
                        mark(a, b, "term", f"{c}: {v}", majority=top)

    # 끝맺음
    para: Counter = Counter()
    style: Counter = Counter()
    lens: list[int] = []
    for i, s in enumerate(doc.sentences):
        u = doc.units[s.unit]
        if u.kind not in PROSE:
            continue
        c = doc.sentence_class(i)
        if c in SENT:
            style[c] += 1
        if u.kind == "para" and c in SENT | NOUNISH:
            para[c] += 1
            if c in NOUNISH:
                mark(s.start, s.end, "noun", c)
        n = count_syllables(doc.sentence_text(i))
        if n:
            lens.append(n)
    groups: dict[int, list[str]] = defaultdict(list)
    for ui, u in enumerate(doc.units):
        if u.kind != "list" or u.group < 0 or not doc.unit_sentences.get(ui):
            continue
        c = doc.sentence_class(doc.unit_sentences[ui][-1])
        if c in SENT:
            groups[u.group].append("sent")
        elif c in NOUNISH:
            groups[u.group].append("frag")
    real_groups = [g for g in groups.values() if len(g) >= 2]
    para_total = sum(para.values())
    style_total = sum(style.values())

    # 요구 표현
    by_form: Counter = Counter()
    by_level: Counter = Counter()
    req_form: Counter = Counter()
    level_forms: dict[str, set] = defaultdict(set)
    for i, (f, a, e) in sorted(sentence_forms(doc).items()):
        by_form[f.id] += 1
        by_level[f.level] += 1
        level_forms[f.level].add(f.id)
        if in_requirement_scope(doc, i):
            req_form[f.id] += 1
        mark(a, e, "req", f.id, level=f.level)
    mixed_levels = sorted(lv for lv, ids in level_forms.items() if len(ids) > 1 and lv not in ("amb", "can"))

    # 검사기: 따옴표 안, 화살표 옆, 같은 줄에 바른 형태가 있는 지적은 예시로 본다
    rules: Counter = Counter()
    clean_rules: Counter = Counter()
    example = 0
    levels: Counter = Counter()
    for f in res.findings:
        ex = (doc.in_quote(f.start, f.end) or bool(ARROW.search(f.context or ""))
              or bool(f.canonical and f.canonical in doc.line_text(f.line)))
        rules[f.rule] += 1
        levels[f.level] += 1
        if ex:
            example += 1
        else:
            clean_rules[f.rule] += 1
        mark(f.start, max(f.end, f.start + 1), "lint", f.rule, level=f.level, message=f.message,
             new=f.context_new, example=ex)
    n_lint = sum(rules.values())

    out = {
        "syllables": syl,
        "eojeol": eojeol,
        "sentences": len(lens),
        "english": {
            **{k: en[k] for k in ("acronym", "capital", "lower")},
            "phrases": phrases,
            "per100_lower": _rate(en["lower"], eojeol, 100),
            "per100_all": _rate(sum(en.values()), eojeol, 100),
            "top_lower": lower_words.most_common(12),
        },
        "gloss": {"total": sum(glosses.values()), "terms": len(glosses),
                  "repeated": sum(n - 1 for n in glosses.values() if n > 1)},
        "paren": {"spaced": paren["spaced"], "attached": paren["attached"]},
        "endings": {
            "para": dict(para),
            "para_noun_ratio": round(sum(para[c] for c in NOUNISH) / para_total, 3) if para_total else None,
            "style": dict(style),
            "hapsyo_ratio": round(style["HAPSYO"] / style_total, 3) if style_total else None,
            "list_groups": len(real_groups),
            "list_mixed": sum(1 for g in real_groups if "sent" in g and "frag" in g),
        },
        "modality": {"forms": dict(by_form), "levels": dict(by_level), "req_forms": dict(req_form),
                     "amb": by_level["amb"], "mixed_levels": mixed_levels},
        "length": {
            "mean": round(statistics.fmean(lens), 1) if lens else None,
            "median": statistics.median(lens) if lens else None,
            "p90": round(statistics.quantiles(lens, n=10)[8], 1) if len(lens) >= 2 else None,
        },
        "translationese": {"by": dict(tr), "total": sum(tr.values()), "per1k": _rate(sum(tr.values()), syl, 1000)},
        "terms": term_counts,
        "term_mixed": mixed_terms,
        "term_minority": minority,
        "lint": {
            "errors": levels["error"], "warnings": levels["warning"], "rules": dict(rules),
            "example_like": example, "clean_rules": dict(clean_rules),
            "per1k": _rate(n_lint, syl, 1000), "per1k_clean": _rate(n_lint - example, syl, 1000),
            "disabled_regions": len(doc.md.disabled),
        },
    }
    if marks:
        out["marks"] = sorted(out_marks, key=lambda m: (m["start"], m["end"]))
    return out


# (키, 이름, 값, 좋은 방향, 근거). 좋은 방향 None은 높낮이로 좋고 나쁨을 가리지 않는 지표다.
METRICS = [
    ("lint_clean", "검사기 위반(예시 제외)/1,000음절", lambda s: s["lint"]["per1k_clean"], "low", "lint"),
    ("noun_ratio", "문단의 명사형 종결 비율", lambda s: s["endings"]["para_noun_ratio"], "low", "lint"),
    ("list_mixed", "문장형·개조식이 섞인 목록 묶음", lambda s: s["endings"]["list_mixed"], "low", "lint"),
    ("req_amb", "수준이 흐린 요구 표현(필요하다·할 것·하도록 한다)", lambda s: s["modality"]["amb"], "low", "lint"),
    ("req_mixed", "형식이 섞인 요구 수준 수", lambda s: len(s["modality"]["mixed_levels"]), "low", "lint"),
    ("en_lower", "소문자 영어 단어/100어절", lambda s: s["english"]["per100_lower"], "low", "skill"),
    ("en_all", "영어 단어 전체/100어절", lambda s: s["english"]["per100_all"], "low", "skill"),
    ("gloss_repeat", "같은 말을 다시 병기한 횟수", lambda s: s["gloss"]["repeated"], "low", "skill"),
    ("paren_spaced", "괄호 앞을 띄운 곳", lambda s: s["paren"]["spaced"], "low", "skill"),
    ("tr_per1k", "번역투 표지/1,000음절", lambda s: s["translationese"]["per1k"], "low", "skill"),
    ("term_minority", "용어 소수 변형 사용", lambda s: s["term_minority"], "low", "skill"),
    ("len_mean", "평균 문장 길이(음절)", lambda s: s["length"]["mean"], None, "neutral"),
    ("hapsyo", "합니다체 비율", lambda s: s["endings"]["hapsyo_ratio"], None, "lint"),
]
METRIC_BY_KEY = {m[0]: m for m in METRICS}
# 대표 실행을 고르는 벡터(사전 등록): 조건 안에서 가장 가운데에 있는 실행을 고른다
VECTOR = ["lint_clean", "en_lower", "noun_ratio", "len_mean"]


def metric_values(st: dict) -> dict:
    return {k: get(st) for k, _, get, _, _ in METRICS}


def medoid(vectors: dict[str, list[float]], all_vectors: list[list[float]]) -> str | None:
    """vectors(이름 → 벡터) 가운데 다른 벡터들과의 거리 합이 가장 작은 이름. 각 성분은 all_vectors로 z점수를 낸다."""
    if not vectors:
        return None
    cols = list(zip(*all_vectors))
    mu = [statistics.fmean(c) for c in cols]
    sd = [statistics.pstdev(c) or 1.0 for c in cols]
    z = {k: [(x - m) / s for x, m, s in zip(v, mu, sd)] for k, v in vectors.items()}

    def dist(a, b):
        return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5

    return min(sorted(z), key=lambda k: sum(dist(z[k], z[o]) for o in z if o != k))


# ── 명령 ───────────────────────────────────────────────────────────


def _load_records(run_dirs: list[Path]) -> list[dict]:
    recs = []
    for d in run_dirs:
        for line in (d / "results.jsonl").open(encoding="utf-8"):
            r = json.loads(line)
            if r.get("invalid") or r.get("skipped") or not r.get("outputs"):
                continue
            r["_dir"] = str(d)
            recs.append(r)
    return recs


def record_text(r: dict) -> str:
    base = Path(r["_dir"]) / r["arm"] / r["task"] / str(r["idx"]) / "out"
    files = [r["primary"]] if r.get("primary") else r["outputs"]
    return "\n\n".join((base / rel).read_text(encoding="utf-8") for rel in files)


def cmd_file(args) -> int:
    for p in args.paths:
        st = analyze(Path(p).read_text(encoding="utf-8"))
        print(f"## {p}")
        for k, name, get, _, kind in METRICS:
            print(f"- {name} [{kind}]: {get(st)}")
    return 0


def cmd_compare(args) -> int:
    """조건 두 개의 지표를 과제별로 맞대어, 지표가 조건을 가르는지 본다."""
    recs = _load_records([Path(d) for d in args.run_dirs])
    x, y = args.pair.split(":")
    vals: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in recs:
        if r["arm"] in (x, y):
            vals[(r["arm"], r["task"])].append(metric_values(analyze(record_text(r))))
    tasks = sorted({t for (a, t) in vals if (x, t) in vals and (y, t) in vals})
    print(f"과제 {len(tasks)}개: {', '.join(tasks)}\n")
    print(f"| 지표 | 근거 | {x} 평균 | {y} 평균 | {y}가 나은 과제 | 같은 과제 | {y}가 못한 과제 |")
    print("|---|---|---|---|---|---|---|")
    for k, name, _, better, kind in METRICS:
        mx, my = [], []
        win = tie = lose = 0
        for t in tasks:
            a = [v[k] for v in vals[(x, t)] if v[k] is not None]
            b = [v[k] for v in vals[(y, t)] if v[k] is not None]
            if not a or not b:
                continue
            ma, mb = statistics.fmean(a), statistics.fmean(b)
            mx.append(ma)
            my.append(mb)
            if better is None:
                continue
            if abs(ma - mb) < 1e-9:
                tie += 1
            elif (mb < ma) == (better == "low"):
                win += 1
            else:
                lose += 1
        fx = f"{statistics.fmean(mx):.2f}" if mx else "-"
        fy = f"{statistics.fmean(my):.2f}" if my else "-"
        w = "-" if better is None else str(win)
        t_ = "-" if better is None else str(tie)
        lo = "-" if better is None else str(lose)
        print(f"| {name} | {kind} | {fx} | {fy} | {w} | {t_} | {lo} |")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="문서 지표")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("file")
    p.add_argument("paths", nargs="+")
    p.set_defaults(func=cmd_file)
    p = sub.add_parser("compare")
    p.add_argument("run_dirs", nargs="+")
    p.add_argument("--pair", default="claude-base:claude-skill")
    p.set_defaults(func=cmd_compare)
    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
