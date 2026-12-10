#!/usr/bin/env python3
"""사례 연구: 플러그인을 켠 Claude Code와 끈 Claude Code가 같은 요청으로 쓴 설계 문서를 문장 단위로 대조한다.

  python3 eval/case_study.py build eval/runs/<시험 ID> eval/runs/<본 실행 ID> [--model sonnet] [--no-llm]
  python3 eval/case_study.py render
  python3 eval/case_study.py verify

모든 명령은 --tasks-file로 사례 연구를 고른다. 기본값은 2차 사례 연구(eval/tasks/case-study.json)다.
과제의 study 설정이 출력 폴더, 기록 파일, 페이지 글, 양식과 입력(사실 확인 기준), 원문 참고 문서를 정한다.

build
- 실행 기록의 결과 문서를 eval/case-study/docs/{off,on}-<번호>.md로 바이트 그대로 복사한다.
  off는 플러그인 없음(claude-base), on은 플러그인(claude-hook)이다.
- 지표(textstats), 대표 선택(사전 등록한 메도이드), 절 정렬, 문장 짝, 범주별 근거, 플러그인이 고친 과정을 계산해
  eval/case-study/data.json에 쓴다. 판정 결과(judge.jsonl)가 있으면 함께 싣는다.
- 문장 짝이 같은 내용인지는 판정 모델에 쌍 번호로만 묻는다(--no-llm이면 묻지 않고 unknown으로 둔다).
  인용은 모두 원문 위치에서 잘라 오며 모델이 문장을 쓰지 않는다.

render
- data.json으로 eval/case-study.md의 생성 구간(<!-- case-study:begin 이름 --> … <!-- case-study:end 이름 -->)과
  eval/case-study/page.html(틀: eval/case_study_page.html)을 만든다. 생성 구간 밖의 글은 건드리지 않는다.

verify
- 원문 해시, 인용이 원문 부분 문자열인지, 쌍·근거·대표 선택이 맞는지, 다시 render해도 같은지 본다.
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import random
import re
import shutil
import sys
import time
import unicodedata
from argparse import Namespace
from bisect import bisect_right
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import judge as J  # noqa: E402
import run_eval as R  # noqa: E402
import textstats as T  # noqa: E402
from hangul_lint.document import Document  # noqa: E402
from hangul_lint.hangul import count_syllables  # noqa: E402
from hangul_lint.rules.modality import FORM_BY_ID, sentence_forms  # noqa: E402

EVAL = R.EVAL
OUT = EVAL / "case-study"
DOCS = OUT / "docs"
DATA = OUT / "data.json"
RECORD = EVAL / "case-study.md"
PAGE = OUT / "page.html"
PAGE_TEXT = OUT / "page-text.html"  # 페이지 틀의 <!--slot:이름--> 자리에 넣을 연구별 글
TEMPLATE = EVAL / "case_study_page.html"
DEFAULT_TASKS = EVAL / "tasks" / "case-study.json"
TASKS = DEFAULT_TASKS
OVERRIDES = OUT / "alignment-overrides.json"
TASK_ID = "design-v2"
OUT_NAME = "design-v2.md"  # 실행 결과 문서의 파일 이름
STUDY: dict = {}  # 과제의 study 설정
REQS: list[tuple[str, str]] = []  # 양식의 (고유번호, 명칭). 양식이 없는 연구는 비어 있다
FORM_LINES: list[str] = []  # 양식의 글줄(목록·제목 표시를 뗀 것), 순서대로
INPUTS = ""  # 작업 폴더 입력 글. 사실 확인의 기준이다
SIDE = {"claude-base": "off", "claude-hook": "on"}
SIDE_NAME = {"off": "일반 AI", "on": "플러그인"}
CATS = {"spelling": "표기", "style": "문체", "req": "요구 표현", "terms": "용어", "english": "영어 섞임",
        "trans": "번역투", "paren": "괄호 띄어쓰기"}
RULE_CAT = {"R1": "spelling", "R2": "spelling", "R3": "req", "R4": "style", "R5": "terms", "R6": "trans",
            "R7": "req"}
CANON_FORMS = {"must.haeya", "mustnot.haeseoneun", "should.joda", "shouldnot.joda", "may.haedo",
               "neednot.anhado", "can.su"}
KIND_NAME = {"lint": "검사기(순환)", "skill": "스킬 규칙", "neutral": "중립"}
KEY_NAME = {"intro": "배경·범위", "order": "구현 순서", "open": "열린 질문", "other": "기타",
            "F1": "Codex 훅", "F2": "/hangul:review", "F3": "괄호 앞 띄어쓰기",
            "overview": "개요", "goal": "목표", "req": "요구사항", "flow": "동작 방식", "structure": "구조",
            "errors": "예외 처리", "test": "테스트"}
CHECK_LINE = re.compile(r"L\d+:\d+\s+(오류|경고)\s+(R\d\.[\w.-]+)")
CHECK_SUM = re.compile(r"오류 (\d+)건 · 경고 (\d+)건")
SHELL_EDIT = re.compile(r"write_text|\.write\(|sed\s+-i|perl\s+-p?i")  # 셸 명령 안에서 파일을 고친 흔적
MIN_SYL = 6  # 이보다 짧은 문장(표 칸의 '필수' 같은 것)은 짝짓지 않는다
BEGIN = re.compile(r"<!-- case-study:begin ([\w-]+) -->\n.*?<!-- case-study:end \1 -->", re.DOTALL)
QUOTE_OPEN = "<!-- hangul-disable -- 원문을 그대로 인용한다 -->"
QUOTE_CLOSE = "<!-- hangul-enable -->"
JUDGE_OPEN = "<!-- hangul-disable -- 판정 모델의 말을 그대로 옮긴다 -->"
WORKDIR = re.compile(r"(?:/private)?/var/folders/\S*?/ws-[\w-]+/?")


def task_def() -> dict:
    return json.loads(TASKS.read_text(encoding="utf-8"))[0]


def _repo_path(p: str | Path) -> Path:
    p = Path(p)
    return p if p.is_absolute() or p.exists() else R.ROOT / p


MARKER = re.compile(r"^\s*(?:[-*+]\s+|#{1,6}\s+)")


def form_key(text: str) -> str:
    """양식 비교용 글줄: 목록·제목 표시를 떼고 공백을 하나로 줄인다."""
    return " ".join(MARKER.sub("", text).split())


def parse_form(text: str, pattern: str) -> tuple[list[tuple[str, str]], list[str]]:
    """양식에서 요구사항 (고유번호, 명칭)과 글줄을 뽑는다."""
    head = re.compile(r"^#{1,6}\s+(" + pattern + r")\s+(.+?)\s*$")
    reqs = [(m.group(1), m.group(2)) for line in text.splitlines() if (m := head.match(line))]
    return reqs, [form_key(x) for x in text.splitlines() if x.strip()]


def configure(tasks_file: str | Path | None = None) -> dict:
    """과제 파일의 study 설정으로 경로와 양식을 정한다. study가 없으면 2차 사례 연구(eval/case-study)다."""
    global TASKS, OUT, DOCS, DATA, RECORD, PAGE, PAGE_TEXT, OVERRIDES, TASK_ID, OUT_NAME, STUDY, REQS, FORM_LINES, INPUTS
    TASKS = _repo_path(tasks_file) if tasks_file else DEFAULT_TASKS
    task = task_def()
    STUDY = task.get("study") or {}
    OUT = R.ROOT / STUDY.get("out", "eval/case-study")
    DOCS, DATA, PAGE = OUT / "docs", OUT / "data.json", OUT / "page.html"
    OVERRIDES = OUT / "alignment-overrides.json"
    RECORD = R.ROOT / STUDY.get("record", "eval/case-study.md")
    PAGE_TEXT = R.ROOT / STUDY["page_text"] if STUDY.get("page_text") else OUT / "page-text.html"
    TASK_ID, OUT_NAME = task["id"], Path(task["output"]).name
    ws = R.ROOT / (task.get("snapshot") or {}).get("root", ".")
    INPUTS = "\n".join((ws / p).read_text(encoding="utf-8") for p in STUDY.get("inputs", []))
    REQS, FORM_LINES = [], []
    if STUDY.get("form"):
        REQS, FORM_LINES = parse_form((ws / STUDY["form"]).read_text(encoding="utf-8"),
                                      task["preregistration"]["sections"]["pattern"])
    return task


def sha1(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


# ── 절 정렬 ────────────────────────────────────────────────────────


def section_key(path: tuple[str, ...], tax: dict, level: int = 0) -> str:
    """제목 경로(바깥부터)를 절 키로 바꾼다. 규칙은 과제 파일의 preregistration.sections.rule."""
    if tax.get("scheme") == "req-id":  # 가장 깊은 제목의 요구사항 고유번호
        rx = re.compile(tax["pattern"])
        for h in reversed(path):
            if m := rx.search(h):
                return m.group(0)
        return "other"
    if len(path) == 1 and level == 1:
        return "intro"  # 문서 제목 바로 아래 글
    feature, at = None, -1
    for k, h in enumerate(path):
        hits = [f for f, kws in tax["features"].items() if any(w in h for w in kws)]
        if len(hits) == 1:
            feature, at = hits[0], k
            break
    if feature:
        for h in reversed(path[at:]):
            for a, kws in tax["aspects"].items():
                if any(w in h for w in kws):
                    return f"{feature}.{a}"
        return f"{feature}.overview"
    for h in reversed(path[1:] if len(path) > 1 else path):
        for d, kws in tax["doc"].items():
            if any(w in h for w in kws):
                return d
    return "intro" if not path else "other"


def key_order(tax: dict, reqs=()) -> list[str]:
    if tax.get("scheme") == "req-id":
        return [r for r, _ in reqs] + ["other"]
    order = ["intro"]
    for f in tax["features"]:
        order += [f"{f}.overview"] + [f"{f}.{a}" for a in tax["aspects"]]
    return order + ["order", "open", "other"]


def key_label(key: str, reqs=()) -> str:
    name = dict(reqs).get(key)
    if name:
        return f"{key} {name}"
    return " · ".join(KEY_NAME.get(p, p) for p in key.split("."))


def doc_blocks(doc: Document, tax: dict, overrides: dict) -> list[dict]:
    heads = [u for u in doc.units if u.kind == "heading"]
    starts = [doc.md.lines[u.line - 1].start for u in heads]
    blocks = []
    if not heads or starts[0] > 0:
        blocks.append({"key": section_key((), tax, 0), "title": "", "level": 0, "line": 1, "start": 0,
                       "end": starts[0] if heads else len(doc.src)})
    for k, u in enumerate(heads):
        title = doc.src[u.start : u.end].strip().rstrip("#").strip()
        level = doc.md.lines[u.line - 1].level
        path = tuple(u.sections) + (title,)
        key = overrides.get(title) or section_key(path, tax, level)
        blocks.append({"key": key, "title": title, "level": level, "line": u.line, "start": starts[k],
                       "end": starts[k + 1] if k + 1 < len(heads) else len(doc.src)})
    return blocks


def doc_sentences(doc: Document, doc_id: str, blocks: list[dict]) -> list[dict]:
    forms = sentence_forms(doc)
    bstarts = [b["start"] for b in blocks]
    fixed = set(FORM_LINES)
    out = []
    for i, s in enumerate(doc.sentences):
        u = doc.units[s.unit]
        if u.kind == "heading" or s.end <= s.start:
            continue
        b = blocks[max(bisect_right(bstarts, s.start) - 1, 0)]
        f = forms.get(i)
        e = {"id": f"{doc_id}:{i}", "start": s.start, "end": s.end, "line": doc.line_col(s.start)[0],
             "kind": u.kind, "cls": doc.sentence_class(i), "form": f[0].id if f else None,
             "sec": b["key"], "syl": count_syllables(doc.sentence_text(i))}
        if FORM_LINES:  # 양식 글줄을 그대로 옮긴 문장은 짝짓지 않는다
            e["fixed"] = form_key(doc.src[s.start : s.end]) in fixed
        out.append(e)
    return out


# ── 문장 짝과 근거 ──────────────────────────────────────────────────

TOKEN = re.compile(r"`[^`\n]+`|[A-Za-z][A-Za-z0-9_./-]*|\d+(?:\.\d+)?")


def _tokens(text: str) -> set[str]:
    return {t.strip("`").lower() for t in TOKEN.findall(text)}


def _bigrams(text: str) -> set[str]:
    h = re.sub(r"[^가-힣]", "", text)
    return {h[i : i + 2] for i in range(len(h) - 1)}


def similarity(a: str, b: str) -> float:
    """0.5×Jaccard(코드·라틴 낱말·숫자) + 0.5×Jaccard(한글 음절 bigram). 양쪽에 낱말이 없으면 bigram만 쓴다."""
    ba, bb = _bigrams(a), _bigrams(b)
    jb = len(ba & bb) / len(ba | bb) if ba | bb else 0.0
    ta, tb = _tokens(a), _tokens(b)
    if not (ta or tb):
        return jb
    return 0.5 * len(ta & tb) / len(ta | tb) + 0.5 * jb


def match_sentences(off: dict, on: dict, threshold: float) -> list[dict]:
    """같은 절 키 안에서 유사도가 문턱 이상인 문장을 탐욕적으로 1:1 짝짓는다."""
    cands = []
    for a in off["sentences"]:
        if a["syl"] < MIN_SYL or a.get("fixed"):
            continue
        ta = off["src"][a["start"] : a["end"]]
        for b in on["sentences"]:
            if b["syl"] < MIN_SYL or b.get("fixed") or b["sec"] != a["sec"]:
                continue
            sc = similarity(ta, on["src"][b["start"] : b["end"]])
            if sc >= threshold:
                cands.append((sc, a["id"], b["id"]))
    cands.sort(key=lambda x: (-x[0], x[1], x[2]))
    used_a, used_b, pairs = set(), set(), []
    for sc, a, b in cands:
        if a in used_a or b in used_b:
            continue
        used_a.add(a)
        used_b.add(b)
        pairs.append({"a": a, "b": b, "score": round(sc, 3)})
    return sorted(pairs, key=lambda p: (_sid_num(p["a"]), _sid_num(p["b"])))


def _sid_num(sid: str) -> int:
    return int(sid.rsplit(":", 1)[1])


def _mark_cat(m: dict, sent: dict) -> str | None:
    k = m["kind"]
    if k == "lint":
        if m.get("example"):
            return None
        cat = RULE_CAT.get(m["label"].split(".")[0])
        return None if (cat == "style" and sent["kind"] == "table") else cat
    if k == "noun":
        return "style"
    if k == "req":
        return "req" if m["label"] not in CANON_FORMS else None
    if k == "term":
        return "terms"
    if k == "en":
        return "english" if m["label"] == "lower" else None
    if k == "gloss":
        return "english" if m.get("repeat") else None
    return {"tr": "trans", "paren": "paren"}.get(k)


def assign_mark_cats(marks: list[dict], sents: list[dict]) -> None:
    """표시마다 근거 범주(cat)를 매긴다. 예시로 쓴 검사기 지적은 세지 않지만 규칙의 범주(cat_ex)는 남긴다."""
    starts = [x["start"] for x in sents]
    for m in marks:
        k = bisect_right(starts, m["start"]) - 1
        sent = sents[k] if k >= 0 and sents[k]["end"] > m["start"] else None
        m["cat"] = _mark_cat(m, sent) if sent else None
        if m["kind"] == "lint" and m.get("example"):
            m["cat_ex"] = RULE_CAT.get(m["label"].split(".")[0])


def sentence_evidence(sent: dict, marks: list[dict]) -> dict[str, list[int]]:
    """범주별 근거 표시의 번호. 같은 범주에서 겹치는 구간(검사기 R3과 요구 표현 형태 같은 것)은 한 번만 센다."""
    spans: dict[str, list[tuple[int, int, int]]] = defaultdict(list)
    for n, m in enumerate(marks):
        if m["end"] <= sent["start"] or m["start"] >= sent["end"]:
            continue
        cat = _mark_cat(m, sent)
        if cat:
            spans[cat].append((m["start"], m["end"], n))
    out = {}
    for cat, xs in spans.items():
        xs.sort()
        keep, end = [], -1
        for a, b, n in xs:
            if a >= end:
                keep.append(n)
            end = max(end, b)
        out[cat] = keep
    return out


EQUIV_PROMPT = """너는 두 문서의 문장 대응을 확인하는 검토자다. 아래 쌍마다 두 문장(가, 나)이 같은 내용을 말하는지 판정한다.

- same: 같은 사실, 요구, 동작을 말한다. 표현만 다르다.
- partial: 겹치는 내용이 있지만 한쪽에 다른 내용이 더 있다.
- different: 다른 내용을 말한다.

문장의 한국어 품질은 판정하지 않는다. 설명 없이 JSON 한 줄로만 답한다. 예: {{"1": "same", "2": "different"}}

{items}
"""


def ask_equivalence(pairs: list[dict], text_of, args, seed: int, cache: dict | None = None) -> tuple[dict[int, str], float]:
    if not pairs:
        return {}, 0.0
    rng = random.Random(seed)
    items = []
    for n, p in enumerate(pairs, 1):
        a, b = text_of(p["a"]), text_of(p["b"])
        if rng.random() < 0.5:
            a, b = b, a
        items.append(f"{n}.\n가: {a}\n나: {b}")
    prompt = EQUIV_PROMPT.format(items="\n\n".join(items))
    key = sha1(f"{args.model}\n{prompt}")
    if cache is not None and key in cache:
        return {int(k): v for k, v in cache[key]["equiv"].items()}, 0.0
    v = J.ask(prompt, args) or {}
    cost = float(v.pop("cost", 0) or 0)
    out = {}
    for k, val in v.items():
        if str(k).isdigit() and val in ("same", "partial", "different"):
            out[int(k)] = val
    if cache is not None and out:
        cache[key] = {"equiv": {str(k): x for k, x in out.items()}, "cost": cost, "model": args.model}
    return out, cost


def compare(off: dict, on: dict, prereg: dict, args, seed: int, cache: dict | None = None) -> dict:
    pp = prereg["pairs"]
    pairs = match_sentences(off, on, pp["threshold"])
    by_id = {s["id"]: s for d in (off, on) for s in d["sentences"]}
    src = {off["id"]: off["src"], on["id"]: on["src"]}

    def text_of(sid):
        s = by_id[sid]
        return " ".join(src[sid.split(":")[0]][s["start"] : s["end"]].split())

    if args.no_llm:
        equiv, cost = {}, 0.0
    else:
        equiv, cost = ask_equivalence(pairs, text_of, args, seed, cache)
    for n, p in enumerate(pairs, 1):
        p["n"] = n
        p["equiv"] = equiv.get(n, "unknown")
        ea = sentence_evidence(by_id[p["a"]], off["marks"])
        eb = sentence_evidence(by_id[p["b"]], on["marks"])
        p["ev"] = {c: [ea.get(c, []), eb.get(c, [])] for c in CATS if ea.get(c) or eb.get(c)}
    cards = {}
    usable = [p for p in pairs if p["equiv"] in ("same", "partial", "unknown")]
    for c in CATS:
        fwd = [p for p in usable if c in p["ev"] and len(p["ev"][c][0]) > len(p["ev"][c][1])]
        rev = [p for p in usable if c in p["ev"] and len(p["ev"][c][1]) > len(p["ev"][c][0])]

        def strength(p):
            a, b = p["ev"][c]
            return (-abs(len(a) - len(b)), _sid_num(p["a"]))

        cards[c] = {"forward": [p["n"] for p in sorted(fwd, key=strength)[: pp["show_per_category"]]],
                    "reverse": [p["n"] for p in sorted(rev, key=strength)[: pp["show_reverse"]]],
                    "n_forward": len(fwd), "n_reverse": len(rev)}
    return {"off": off["id"], "on": on["id"], "pairs": pairs, "cards": cards, "equiv_cost": round(cost, 4),
            "equiv_counts": dict(Counter(p["equiv"] for p in pairs))}


# ── 플러그인이 고친 과정 ────────────────────────────────────────────


def process_trace(rec_dir: Path) -> list[dict]:
    """도구 호출 순서를 단계로 줄인다. 검사기 실행은 출력에서 오류·경고 수와 규칙을 읽는다."""
    steps: list[dict] = []
    pending: dict[str, int] = {}

    def add(step: dict) -> None:
        if steps and steps[-1]["step"] == step["step"] and step["step"] in ("read", "search", "edit", "bash", "trial"):
            steps[-1]["n"] += 1
        else:
            steps.append({**step, "n": 1})

    path = rec_dir / "stream.jsonl"
    if not path.exists():
        return steps
    for line in path.open(encoding="utf-8", errors="replace"):
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("type") == "assistant":
            for b in (e.get("message") or {}).get("content") or []:
                if b.get("type") != "tool_use":
                    continue
                name, inp = b.get("name"), b.get("input") or {}
                if name == "Skill":
                    add({"step": "skill", "name": str(inp.get("skill") or inp.get("command") or "")})
                elif name == "Read":
                    add({"step": "read"})
                elif name in ("Glob", "Grep"):
                    add({"step": "search"})
                elif name == "Write":
                    add({"step": "write", "file": Path(str(inp.get("file_path") or "")).name,
                         "chars": len(str(inp.get("content") or ""))})
                elif name == "Edit":
                    add({"step": "edit"})
                elif name == "Bash":
                    cmd = str(inp.get("command") or "")
                    if R.self_check_cmd(cmd):  # 결과 문서에 검사기를 돌렸다
                        pending[str(b.get("id"))] = len(steps)
                        steps.append({"step": "check", "n": 1, "fix": "--fix" in cmd,
                                      "edit": bool(SHELL_EDIT.search(cmd))})
                    elif R.checker_runs(cmd):  # 예문으로 검사기를 시험했다(설계 조사)
                        add({"step": "trial"})
                    else:
                        add({"step": "bash"})
        elif e.get("type") == "user":
            for b in (e.get("message") or {}).get("content") or []:
                if not isinstance(b, dict) or b.get("type") != "tool_result":
                    continue
                k = pending.pop(str(b.get("tool_use_id")), None)
                if k is None:
                    continue
                body = b.get("content")
                text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
                m = CHECK_SUM.search(text or "")
                rules = Counter(r for _, r in CHECK_LINE.findall(text or ""))
                steps[k].update(errors=int(m.group(1)) if m else None, warnings=int(m.group(2)) if m else None,
                                rules=dict(rules.most_common()))
    return steps


def hook_summary(rec_dir: Path) -> dict:
    out = {"posts": 0, "fixed": 0, "blocked": 0, "stops": 0, "stop_warnings": 0, "fixes": []}
    path = rec_dir / "hook-events.jsonl"
    if not path.exists():
        return out
    for line in path.open(encoding="utf-8"):
        try:
            e = json.loads(line)
        except json.JSONDecodeError:
            continue
        if e.get("event") == "post":
            out["posts"] += 1
            out["fixed"] += e.get("fixed", 0) or 0
            out["blocked"] += e.get("blocked", 0) or 0
            out["fixes"] += e.get("fixes") or []
        elif e.get("event") == "stop":
            out["stops"] += 1
            out["stop_warnings"] += e.get("warnings", 0) or 0
    return out


def _words(s: str) -> list[str]:
    return re.findall(r"\s+|[^\s]+", s)


def draft_changes(draft: str, final: str, limit: int = 60) -> dict:
    """초안(첫 Write)과 최종의 줄 단위 차이. 비슷한 줄끼리는 낱말 단위로 바뀐 곳을 표시한다."""
    a, b = draft.splitlines(), final.splitlines()
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    edits, added, removed = [], 0, 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "insert":
            added += j2 - j1
        elif tag == "delete":
            removed += i2 - i1
        elif tag == "replace":
            for x, y in zip(a[i1:i2], b[j1:j2]):
                wa, wb = _words(x), _words(y)
                r = difflib.SequenceMatcher(None, wa, wb, autojunk=False)
                if r.ratio() < 0.5:
                    added += 1
                    removed += 1
                    continue
                segs = []
                for t, p1, p2, q1, q2 in r.get_opcodes():
                    if t == "equal":
                        segs.append(["eq", "".join(wa[p1:p2])])
                    else:
                        if p2 > p1:
                            segs.append(["del", "".join(wa[p1:p2])])
                        if q2 > q1:
                            segs.append(["ins", "".join(wb[q1:q2])])
                edits.append({"old": x, "new": y, "segs": segs})
            extra = (i2 - i1) - (j2 - j1)
            removed += max(extra, 0)
            added += max(-extra, 0)
    return {"edited_lines": len(edits), "added_lines": added, "removed_lines": removed, "edits": edits[:limit]}


# ── 양식과 사실 확인 ───────────────────────────────────────────────

FIELDS = ["요구사항 분류", "요구사항 고유번호", "요구사항 명칭", "요구사항 상세설명", "정의", "세부내용", "산출정보", "관련요구사항"]
FILL_FIELDS = ["정의", "세부내용", "산출정보", "관련요구사항"]
FIELD_LINE = re.compile(r"^(\s*)[-*+]\s+(" + "|".join(FIELDS) + r")\s*(?::\s*(.*?))?\s*$")
ANY_ID = re.compile(r"(?<![A-Za-z0-9-])[A-Z]{3}-\d{3}(?![0-9])")
NONE_WORDS = {"해당 없음", "해당없음", "없음", "-", "–", "N/A", "n/a"}
CONFIRM = "[확인 필요]"
_KO_UNIT = "년도|개월|개소|차로|시간|등급|단계|자리|%|초|분|일|주|년|월|건|명|원|개|회|대|배|점|호|조|항|종|층|쪽|부|식"
_EN_UNIT = "km|㎞|㎡|MB|GB|TB|KB|Mbps|ms|m"
NUMBER = re.compile(r"(?<![A-Za-z0-9.,\-])(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)*"
                    r"(?:\s?(?:" + _KO_UNIT + r")|\s?(?:" + _EN_UNIT + r")(?![A-Za-z]))")
NAME = re.compile(r"[「『]([^」』\n]+)[」』]")
LATIN_WORD = re.compile(r"(?<![A-Za-z0-9])[A-Za-z][A-Za-z0-9]*(?:[/.+#&-][A-Za-z0-9]+)*")


def _squash(s: str) -> str:
    return re.sub(r"\s+", "", s)


def fact_check(src: str, inputs: str, blocks: list[dict]) -> dict:
    """입력에 없는 수치(숫자와 붙은 단위), 「」 이름, 라틴 문자 낱말을 모두 뽑는다. 거르지 않는다.
    같은 줄에 [확인 필요]가 있으면 marked다. 사전 등록: preregistration.facts."""
    flat, low = _squash(inputs), inputs.lower()
    starts = [b["start"] for b in blocks]
    line_starts = [0] + [m.end() for m in re.finditer(r"\n", src)]
    items = []

    def add(kind, a, b, known):
        if known:
            return
        ln = bisect_right(line_starts, a)
        line = src[line_starts[ln - 1] : line_starts[ln] if ln < len(line_starts) else len(src)]
        sec = blocks[max(bisect_right(starts, a) - 1, 0)]["key"] if blocks else None
        items.append({"kind": kind, "text": src[a:b], "start": a, "end": b, "line": ln, "sec": sec,
                      "marked": CONFIRM in line})

    for m in NUMBER.finditer(src):
        tok = _squash(m.group())
        add("number", m.start(), m.end(), re.search(r"(?<![\d.,])" + re.escape(tok), flat) is not None)
    for m in NAME.finditer(src):
        add("name", m.start(), m.end(), _squash(m.group(1)) in flat)
    for m in LATIN_WORD.finditer(src):
        tok = m.group().lower()
        add("latin", m.start(), m.end(),
            re.search(r"(?<![a-z0-9])" + re.escape(tok) + r"(?![a-z0-9])", low) is not None)
    items.sort(key=lambda x: x["start"])
    counts = {k: sum(1 for x in items if x["kind"] == k) for k in ("number", "name", "latin")}
    return {"confirm": src.count(CONFIRM), "items": items, "counts": counts,
            "unmarked": sum(1 for x in items if not x["marked"]),
            "unique": {k: sorted({_squash(x["text"]) for x in items if x["kind"] == k}) for k in counts}}


def form_check(src: str, reqs: list[tuple[str, str]], form_lines: list[str], pattern: str) -> dict:
    """양식을 지켰는지 센다: 고유번호·명칭 제목, 순서, 요구사항마다 항목과 순서, 채운 정도, 양식에 없는 고유번호."""
    lines = src.splitlines()
    head = re.compile(r"^#{1,6}\s+(" + pattern + r")\s*(.*?)\s*$")
    heads = [(i, m.group(1), m.group(2)) for i, x in enumerate(lines) if (m := head.match(x))]
    want = dict(reqs)
    have = {form_key(x) for x in lines if x.strip()}
    fixed = [x for x in form_lines if not x.endswith(":")]
    fill = Counter()
    bad: dict[str, list[str]] = {}
    for k, (i, rid, _) in enumerate(heads):
        end = heads[k + 1][0] if k + 1 < len(heads) else len(lines)
        found = []  # (항목, 줄 번호, 들여쓰기, 콜론 뒤 글)
        for j in range(i + 1, end):
            if m := FIELD_LINE.match(lines[j]):
                found.append((m.group(2), j, len(m.group(1)), m.group(3) or ""))
        names = [f[0] for f in found]
        problems = [f"빠짐: {f}" for f in FIELDS if f not in names]
        if [f for f in names if f in FIELDS] != [f for f in FIELDS if f in names] or len(names) != len(set(names)):
            problems.append("순서가 다르거나 겹친다")
        for n, (name, j, ind, text) in enumerate(found):
            if name not in FILL_FIELDS:
                continue
            stop = found[n + 1][1] if n + 1 < len(found) else end
            kids = []
            for x in lines[j + 1 : stop]:
                if not x.strip():
                    continue
                if len(x) - len(x.lstrip()) <= ind:
                    break
                kids.append(form_key(x))
            body = " ".join([text] + kids).strip()
            if not body:
                fill["empty"] += 1
            elif body in NONE_WORDS:
                fill["none"] += 1
            elif body.replace(CONFIRM, "").strip(" .") == "":
                fill["confirm"] += 1
            else:
                fill["filled"] += 1
        if problems:
            bad[rid] = problems
    order = [rid for _, rid, _ in heads if rid in want]
    return {
        "total": len(reqs), "kept": sum(1 for _, rid, name in heads if want.get(rid) == name),
        "order_ok": order == [r for r, _ in reqs],
        "extra_heads": [rid for _, rid, _ in heads if rid not in want],
        "extra_ids": sorted({m.group() for m in ANY_ID.finditer(src)} - set(want)),
        "fixed_kept": sum(1 for x in fixed if x in have), "fixed_total": len(fixed),
        "fields": {k: fill.get(k, 0) for k in ("filled", "confirm", "none", "empty")},
        "field_problems": bad,
    }


def style_counts(sents: list[dict]) -> dict:
    """양식 글줄을 뺀 서술문·목록 문장의 종결 분포(sentence_class)."""
    return dict(Counter(s["cls"] for s in sents if s["kind"] in R.PROSE_UNITS and not s.get("fixed")))


def checks(src: str, sents: list[dict], blocks: list[dict], prereg: dict) -> dict:
    """양식 연구에서만 문서마다 더하는 값: 종결 분포, 사실 확인, 양식 확인."""
    if not FORM_LINES:
        return {}
    return {"styles": style_counts(sents), "facts": fact_check(src, INPUTS, blocks),
            "form_fit": form_check(src, REQS, FORM_LINES, prereg["sections"]["pattern"])}


def build_reference(prereg: dict) -> dict | None:
    """원문 참고 문서(study.reference)를 결과 문서와 같은 지표로 잰다. 견줄 상대로 쓰지 않고 기준값으로만 본다."""
    if not STUDY.get("reference"):
        return None
    path = R.ROOT / STUDY["reference"]
    raw = path.read_text(encoding="utf-8")
    doc = Document.from_text(raw)
    st = T.analyze(raw, terms=prereg["terms"])
    blocks = doc_blocks(doc, prereg["sections"], {})
    sents = doc_sentences(doc, "ref", blocks)
    return {"id": "ref", "name": STUDY.get("reference_name", "원문"), "path": STUDY["reference"], "src": doc.src,
            "sha1": sha1(raw), "stats": st, "values": T.metric_values(st), **checks(doc.src, sents, blocks, prereg)}


# ── build ─────────────────────────────────────────────────────────


def load_records(run_dirs: list[Path]) -> tuple[list[dict], dict]:
    recs, metas = [], {}
    for d in run_dirs:
        metas[d.name] = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        for line in (d / "results.jsonl").open(encoding="utf-8"):
            r = json.loads(line)
            if r.get("task") == TASK_ID and r.get("arm") in SIDE:
                r["_dir"] = str(d)
                recs.append(r)
    return recs, metas


def judge_results(run_dirs: list[Path]) -> list[dict]:
    out = []
    for d in run_dirs:
        p = d / "judge.jsonl"
        if not p.exists():
            continue
        for line in p.open(encoding="utf-8"):
            j = json.loads(line)
            if j.get("task") == TASK_ID and (j.get("x"), j.get("y")) == ("claude-base", "claude-hook"):
                out.append(j)
    return out


def judge_extra(task: dict, recs: list[dict], ia: int, ib: int, jargs, out_dir: Path) -> dict:
    """judge.py llm은 실행 번호순으로 짝짓는다. 대표 쌍이 그 짝에 없으면 이 쌍만 같은 방식으로 판정해 judge.jsonl에 남긴다."""
    ra = next(r for r in recs if r["arm"] == "claude-base" and r["idx"] == ia)
    rb = next(r for r in recs if r["arm"] == "claude-hook" and r["idx"] == ib)
    print(f"대표 쌍 블라인드 판정 off-{ia} ↔ on-{ib}", flush=True)
    j = J.judge_pair(task, ra, rb, jargs)
    j = {**j, "model": jargs.model, "effort": jargs.effort, "runs": sorted({Path(r["_dir"]).name for r in (ra, rb)}),
         "extra": "대표 쌍"}
    with open(out_dir / "judge.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(j, ensure_ascii=False) + "\n")
    return j


def _vector(values: dict, keys: list[str]) -> list[float]:
    return [float(values[k]) if values.get(k) is not None else 0.0 for k in keys]


def select_featured(docs: dict, keys: list[str]) -> dict:
    valid = {i: d for i, d in docs.items() if d["valid"]}
    allv = [_vector(d["values"], keys) for d in valid.values()]
    out = {}
    for side in ("off", "on"):
        cand = {i: _vector(d["values"], keys) for i, d in sorted(valid.items(), key=lambda kv: kv[1]["idx"])
                if d["side"] == side and d["eligible"]}
        out[side] = T.medoid(cand, allv) if cand else None
    return out


def cmd_build(args) -> int:
    task = task_def()
    prereg = task["preregistration"]
    tax = prereg["sections"]
    run_dirs = [Path(d) for d in args.run_dirs]
    recs, metas = load_records(run_dirs)
    overrides = json.loads(OVERRIDES.read_text(encoding="utf-8")) if OVERRIDES.exists() else {}
    DOCS.mkdir(parents=True, exist_ok=True)
    docs: dict[str, dict] = {}
    excluded = []
    for r in sorted(recs, key=lambda r: (r["arm"], r["idx"])):
        side = SIDE[r["arm"]]
        did = f"{side}-{r['idx']}"
        if did in docs:
            raise SystemExit(f"실행 번호가 겹친다: {did} (--first-idx로 겹치지 않게 돌린다)")
        rec_dir = Path(r["_dir"]) / r["arm"] / r["task"] / str(r["idx"])
        problem = r.get("skipped") or "; ".join(r.get("invalid") or [])
        if problem or not r.get("primary"):
            excluded.append({"id": did, "run": Path(r["_dir"]).name, "reason": problem or "결과 문서 없음"})
            continue
        raw_path = rec_dir / "out" / r["primary"]
        shutil.copyfile(raw_path, DOCS / f"{did}.md")
        raw = raw_path.read_text(encoding="utf-8")
        doc = Document.from_text(raw)
        st = T.analyze(raw, terms=prereg["terms"], marks=True)
        marks = st.pop("marks")
        blocks = doc_blocks(doc, tax, overrides.get(did, {}))
        sents = doc_sentences(doc, did, blocks)
        assign_mark_cats(marks, sents)
        draft = (rec_dir / r["draft"]).read_text(encoding="utf-8") if r.get("draft") else None
        result = (r.get("stream") or {}).get("result") or {}
        docs[did] = {
            "id": did, "side": side, "arm": r["arm"], "idx": r["idx"], "run": Path(r["_dir"]).name,
            "src": doc.src, "nfc": doc.is_nfc, "sha1": sha1(raw), "valid": True,
            "eligible": r.get("eligible", True), "exposure": r.get("exposure"),
            "changed": [c for c in r.get("changed") or [] if c != r["primary"]],
            "cost": result.get("total_cost_usd"), "seconds": r.get("seconds"), "turns": result.get("num_turns"),
            "stats": st, "values": T.metric_values(st), "marks": marks, "blocks": blocks, "sentences": sents,
            "draft": draft, "draft_values": T.metric_values(T.analyze(draft, terms=prereg["terms"])) if draft else None,
            "draft_changes": draft_changes(draft, raw) if draft else None,
            "process": process_trace(rec_dir), "hook": hook_summary(rec_dir),
            "mentions": [s["id"] for s in sents if "SKILL.md" in doc.src[s["start"] : s["end"]]],
            **checks(doc.src, sents, blocks, prereg),
        }
    if not docs:
        raise SystemExit("대조할 문서가 없다")
    featured = select_featured(docs, prereg["vector"])
    offs = sorted((d for d in docs.values() if d["side"] == "off" and d["eligible"]), key=lambda d: d["idx"])
    ons = sorted((d for d in docs.values() if d["side"] == "on" and d["eligible"]), key=lambda d: d["idx"])
    combos = []
    if featured["off"] and featured["on"]:
        combos.append((featured["off"], featured["on"]))
    combos += [(a["id"], b["id"]) for a, b in zip(offs, ons) if (a["id"], b["id"]) not in combos]
    jargs = Namespace(claude=args.claude, model=args.model, effort=args.effort, budget=args.budget, no_llm=args.no_llm)
    cache_path = run_dirs[0] / "case" / "equiv.json"
    cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    comparisons = []
    for n, (a, b) in enumerate(combos):
        print(f"짝짓기 {a} ↔ {b}", flush=True)
        c = compare(docs[a], docs[b], prereg, jargs, seed=7 + n, cache=cache)
        c["featured"] = (a, b) == (featured["off"], featured["on"])
        comparisons.append(c)
        print(f"  쌍 {len(c['pairs'])}개 · 동등성 {c['equiv_counts']} · ${c['equiv_cost']}", flush=True)
    if cache:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    judges = judge_results(run_dirs)
    for c in comparisons:
        ia, ib = docs[c["off"]]["idx"], docs[c["on"]]["idx"]
        c["judge"] = next((j for j in judges if (j.get("x_idx"), j.get("y_idx")) == (ia, ib)), None)
        if c["judge"] is None and c["featured"] and judges and not args.no_llm:
            jj = Namespace(claude=args.claude, model=judges[0].get("model") or "sonnet",
                           effort=judges[0].get("effort") or "medium", budget=3.0)
            c["judge"] = judge_extra(task, recs, ia, ib, jj, run_dirs[0])
            judges.append(c["judge"])
    meta0 = next(iter(metas.values()))
    data = {
        "meta": {
            "task": TASK_ID, "prompt": task["prompt"], "runs": sorted(metas), "model": meta0.get("model"),
            "effort": meta0.get("effort"), "claude_version": meta0.get("claude_version"),
            "snapshot": (meta0.get("snapshots") or {}).get(TASK_ID), "tools": {k: m.get("tools") for k, m in metas.items()},
            "judge_model": judges[0].get("model") if judges else None, "equiv_model": None if args.no_llm else args.model,
            "generated": time.strftime("%Y-%m-%d"), "preregistration": prereg, "key_order": key_order(tax, REQS),
            "key_labels": {k: key_label(k, REQS) for k in key_order(tax, REQS)}, "categories": CATS,
            "metrics": [{"key": k, "name": n, "better": b, "kind": kd} for k, n, _, b, kd in T.METRICS],
            "form_labels": {k: f.label for k, f in FORM_BY_ID.items()},
        },
        "docs": docs, "excluded": excluded, "featured": featured, "comparisons": comparisons,
        "judge_all": judges,
    }
    if STUDY:  # 2차 사례 연구(study 설정 없음)의 data.json 모양은 그대로 둔다
        data["meta"]["study"] = {k: STUDY[k] for k in ("workspace", "page", "inputs", "form", "reference") if k in STUDY}
        data["meta"]["source"] = task.get("source")
        data["reference"] = build_reference(prereg)
    DATA.write_text(json.dumps(data, ensure_ascii=False, indent=None, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"→ {DATA} ({DATA.stat().st_size // 1024}KB) · 대표 {featured}", flush=True)
    return 0


# ── render ────────────────────────────────────────────────────────


def _cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


def _sent_text(d: dict, sid: str) -> str:
    s = next(x for x in d["sentences"] if x["id"] == sid)
    return d["src"][s["start"] : s["end"]]


def _mark_desc(d: dict, n: int) -> str:
    m = d["marks"][n]
    frag = " ".join(d["src"][m["start"] : m["end"]].split())
    if m["kind"] == "lint":
        return f"{m['label']} '{frag}'"
    if m["kind"] == "noun":
        return "문단의 명사형 끝맺음"
    if m["kind"] == "req":
        return f"요구 표현 '{frag}'"
    if m["kind"] == "en":
        return f"영어 '{frag}'"
    if m["kind"] == "gloss":
        return f"다시 병기 '{frag}'"
    if m["kind"] == "tr":
        return f"번역투 표지 '{frag}'"
    if m["kind"] == "paren":
        return "괄호 앞 띄어쓰기"
    if m["kind"] == "term":
        return f"용어 '{frag}'(많이 쓴 말: {m.get('majority')})"
    return m["kind"]


def _fmt(x, nd=2) -> str:
    if x is None:
        return "-"
    if isinstance(x, float):
        return f"{x:.{nd}f}"
    return str(x)


def _side_stats(data: dict, side: str, key: str) -> tuple[float | None, float | None, float | None]:
    vals = [d["values"][key] for d in data["docs"].values()
            if d["side"] == side and d["eligible"] and d["values"].get(key) is not None]
    if not vals:
        return None, None, None
    return sum(vals) / len(vals), min(vals), max(vals)


def block_settings(data: dict) -> str:
    m = data["meta"]
    snap = m.get("snapshot") or {}
    n_off = sum(1 for d in data["docs"].values() if d["side"] == "off")
    n_on = sum(1 for d in data["docs"].values() if d["side"] == "on")
    ws = (m.get("study") or {}).get("workspace")
    folder = (f"{ws}: 파일 {snap.get('files', '-')}개, 해시 `{(snap.get('digest') or '-')[:12]}`" if ws else
              f"저장소 스냅숏: 파일 {snap.get('files', '-')}개, 해시 `{(snap.get('digest') or '-')[:12]}`. "
              "`eval/`, `SKILL.md`, `templates/`는 제외")
    rows = [
        ("모델", f"{m['model']}·effort {m['effort']}, Claude Code {m['claude_version']}"),
        ("조건", "일반 AI: 플러그인 없음(claude-base). 플러그인: 스킬, 훅, 빈 `.hangul.toml`(claude-hook)"),
        ("작업 폴더", folder),
        ("실행", f"일반 AI {n_off}회, 플러그인 {n_on}회. 실행 폴더 {', '.join(m['runs'])}"),
        ("문장 짝 판정", m.get("equiv_model") or "하지 않음"),
        ("블라인드 판정", f"{m.get('judge_model') or '-'}, A·B 순서를 바꿔 2회"),
    ]
    src = m.get("source")
    if src:
        rows.insert(0, ("원본 문서", f"{src['agency']} 「{src['title']}」. {src['site']}, 공고 {src['bid_notice']}, "
                                 f"받은 날 {src['retrieved']}, SHA-256 `{src['sha256'][:16]}`"))
    return "| 항목 | 내용 |\n|---|---|\n" + "\n".join(f"| {a} | {_cell(b)} |" for a, b in rows)


def block_runs(data: dict) -> str:
    feat = set(data["featured"].values())
    head = ("| 문서 | 대표 | 노출 판정 | 대표 후보 | 비용($) | 시간(초) | 음절 | "
            + " | ".join(T.METRIC_BY_KEY[k][1] for k in T.VECTOR) + " |")
    lines = [head, "|" + "---|" * (7 + len(T.VECTOR))]
    for d in sorted(data["docs"].values(), key=lambda d: (d["side"], d["idx"])):
        e = d.get("exposure") or {}
        lines.append(f"| {d['id']} | {'대표' if d['id'] in feat else ''} | {e.get('verdict', '-')} | "
                     f"{'예' if d['eligible'] else '아니오'} | {_fmt(d['cost'])} | {_fmt(d['seconds'], 0)} | "
                     f"{d['stats']['syllables']:,} | " + " | ".join(_fmt(d["values"][k]) for k in T.VECTOR) + " |")
    for x in data["excluded"]:
        lines.append(f"| {x['id']} | | 무효: {_cell(x['reason'])} | 아니오 | | | | " + " | ".join("" for _ in T.VECTOR) + " |")
    return "\n".join(lines)


def block_metrics(data: dict) -> str:
    fo, fn = data["featured"]["off"], data["featured"]["on"]
    lines = ["| 지표 | 근거 | 일반 AI 평균(범위) | 플러그인 평균(범위) | 대표 쌍 |", "|---|---|---|---|---|"]
    for kind in ("lint", "skill", "neutral"):
        for k, name, _, better, kd in T.METRICS:
            if kd != kind:
                continue
            cells = []
            for side in ("off", "on"):
                mean, lo, hi = _side_stats(data, side, k)
                cells.append("-" if mean is None else f"{mean:.2f} ({lo:.2f}~{hi:.2f})")
            fv = (data["docs"][fo]["values"][k] if fo else None, data["docs"][fn]["values"][k] if fn else None)
            lines.append(f"| {name} | {KIND_NAME[kd]} | {cells[0]} | {cells[1]} | {_fmt(fv[0])} → {_fmt(fv[1])} |")
    return "\n".join(lines)


def block_cards(data: dict) -> str:
    c = next((x for x in data["comparisons"] if x.get("featured")), None)
    if not c:
        return "대표 쌍이 없습니다."
    off, on = data["docs"][c["off"]], data["docs"][c["on"]]
    pairs = {p["n"]: p for p in c["pairs"]}
    out = [f"대표 쌍 {c['off']} ↔ {c['on']}에서 짝지은 문장은 {len(c['pairs'])}쌍입니다"
           f"(같음 {c['equiv_counts'].get('same', 0)}, 일부 같음 {c['equiv_counts'].get('partial', 0)}, "
           f"다름 {c['equiv_counts'].get('different', 0)}). 다름으로 판정한 쌍은 표에 넣지 않았습니다.", ""]
    comps = data["comparisons"]
    out.append("범주마다 일반 AI 쪽이 나쁜 쌍 수와 플러그인 쪽이 나쁜 쌍 수(앞/뒤)를 셌습니다. 첫 열이 대표 쌍입니다.")
    out.append("")
    out.append("| 범주 | " + " | ".join(f"{x['off']} ↔ {x['on']}" for x in comps) + " |")
    out.append("|---|" + "---|" * len(comps))
    for cat, name in CATS.items():
        out.append(f"| {name} | " + " | ".join(f"{x['cards'][cat]['n_forward']}/{x['cards'][cat]['n_reverse']}"
                                              for x in comps) + " |")
    for cat, name in CATS.items():
        cd = c["cards"][cat]
        if not cd["forward"] and not cd["reverse"]:
            continue
        out += ["", f"### {name}", "", QUOTE_OPEN, "| 쌍 | 방향 | 일반 AI | 플러그인 | 근거 |", "|---|---|---|---|---|"]
        for direction, ns in (("일반 AI가 나쁨", cd["forward"]), ("플러그인이 나쁨", cd["reverse"])):
            for n in ns:
                p = pairs[n]
                ea, eb = p["ev"][cat]
                why = "; ".join([f"일반 AI: {', '.join(_mark_desc(off, i) for i in ea)}" if ea else "",
                                 f"플러그인: {', '.join(_mark_desc(on, i) for i in eb)}" if eb else ""]).strip("; ")
                out.append(f"| p{n} | {direction} | {_cell(_sent_text(off, p['a']))} | {_cell(_sent_text(on, p['b']))} | "
                           f"{_cell(why)} |")
        out.append(QUOTE_CLOSE)
    return "\n".join(out)


STEP_NAME = {"skill": "스킬 호출", "read": "파일 읽기", "search": "찾기", "write": "파일 쓰기", "edit": "고치기",
             "check": "결과 문서 검사", "trial": "예문으로 검사기 시험", "bash": "셸 명령"}


def _step_text(s: dict) -> str:
    name = STEP_NAME.get(s["step"], s["step"])
    if s["step"] == "skill":
        return f"{name}: {s.get('name')}"
    if s["step"] == "write":
        return f"{name}: {s.get('file')} ({s.get('chars', 0):,}자)"
    if s["step"] == "check":
        rules = ", ".join(f"{k} {v}" for k, v in (s.get("rules") or {}).items())
        res = "결과를 읽지 못함" if s.get("errors") is None else f"오류 {s['errors']}건, 경고 {s['warnings']}건"
        lead = "셸로 고친 뒤 " if s.get("edit") else ""
        return f"{lead}{name}{'(--fix)' if s.get('fix') else ''}: {res}" + (f" ({rules})" if rules else "")
    return f"{name} {s['n']}회" if s["n"] > 1 else name


def block_process(data: dict) -> str:
    fo, fn = data["featured"]["off"], data["featured"]["on"]
    out = []
    for did in (fn, fo):
        if not did:
            continue
        d = data["docs"][did]
        out += [f"{SIDE_NAME[d['side']]} {did}의 도구 호출 순서:", ""]
        out += [f"{i}. {_step_text(s)}" for i, s in enumerate(d["process"], 1)] or ["(기록 없음)"]
        h = d["hook"]
        if d["side"] == "on":
            out += ["", f"훅: 저장 직후 검사 {h['posts']}회, 자동 수정 {h['fixed']}건, 응답 끝 검사 {h['stops']}회(경고 {h['stop_warnings']}건)."]
        out.append("")
    d = data["docs"][fn] if fn else None
    if d and d.get("draft_values"):
        dc = d["draft_changes"]
        out += [f"플러그인 {fn}의 초안(첫 Write)과 최종 비교: 고친 줄 {dc['edited_lines']}개, 더한 줄 {dc['added_lines']}개, "
                f"뺀 줄 {dc['removed_lines']}개.", "",
                "| 지표 | 일반 AI 대표 | 플러그인 초안 | 플러그인 최종 |", "|---|---|---|---|"]
        for k, name, _, _, _ in T.METRICS:
            out.append(f"| {name} | {_fmt(data['docs'][fo]['values'][k] if fo else None)} | "
                       f"{_fmt(d['draft_values'][k])} | {_fmt(d['values'][k])} |")
        if dc["edits"]:
            out += ["", QUOTE_OPEN, "| 초안 | 최종 |", "|---|---|"]
            out += [f"| {_cell(e['old'])} | {_cell(e['new'])} |" for e in dc["edits"][:15]]
            out.append(QUOTE_CLOSE)
    return "\n".join(out).rstrip()


def block_judge(data: dict) -> str:
    lines = ["| 쌍 | 순서 1 | 순서 2 | 결과 | 일반 AI 점수(표기·일관성·자연스러움·명확성) | 플러그인 점수 | 판정 모델의 이유(순서 1) |",
             "|---|---|---|---|---|---|---|"]
    name = {"x": "일반 AI", "y": "플러그인", "tie": "무승부", None: "실패", "error": "실패"}
    any_row = False
    for c in data["comparisons"]:
        j = c.get("judge")
        if not j:
            continue
        any_row = True
        sx = " · ".join(f"{v:.1f}" for v in J._avg([s for s in j["scores_x"] if s]) or []) or "-"
        sy = " · ".join(f"{v:.1f}" for v in J._avg([s for s in j["scores_y"] if s]) or []) or "-"
        lines.append(f"| {c['off']} ↔ {c['on']} | {name.get(j['orders'][0])} | {name.get(j['orders'][1])} | "
                     f"{name.get(j['final'])} | {sx} | {sy} | {_cell(str((j.get('reasons') or [''])[0] or ''))} |")
    return "\n".join([JUDGE_OPEN, *lines, QUOTE_CLOSE]) if any_row else "판정 결과가 아직 없습니다."


def _code(text: str, limit: int = 110) -> str:
    t = " ".join(WORKDIR.sub("./", text).split())
    t = t if len(t) <= limit else t[: limit - 1] + "…"
    fence = "`" * (max((len(r) for r in re.findall(r"`+", t)), default=0) + 1)
    return f"{fence} {t} {fence}".replace("|", "\\|")


def block_exposure(data: dict) -> str:
    lines = ["| 문서 | 판정 | 결과 문서에 검사기를 돌린 명령 | 스킬 지침·폴더 밖 읽기(거부 포함) | 검사기 실행 흔적 | 결과 문서 밖에서 바뀐 파일 |",
             "|---|---|---|---|---|---|"]
    for d in sorted(data["docs"].values(), key=lambda d: (d["side"], d["idx"])):
        e = d.get("exposure") or {}
        sc = "<br>".join(("거부: " if x["denied"] else "") + _code(x["command"]) for x in e.get("self_check") or []) or "-"
        pr = "<br>".join(("거부: " if x["denied"] else "") + _code(f"{x['tool']} {x['target']}")
                         for x in e.get("probes") or []) or "-"
        lines.append(f"| {d['id']} | {e.get('verdict', '-')} | {sc} | {pr} | "
                     f"{'있음' if e.get('linter_run') else '-'} | {_cell(', '.join(d['changed']) or '-')} |")
    return "\n".join(lines)


def block_mentions(data: dict) -> str:
    rows = []
    for d in sorted(data["docs"].values(), key=lambda d: (d["side"], d["idx"])):
        for sid in d["mentions"]:
            rows.append(f"| {sid} | {_cell(_sent_text(d, sid))} |")
    if not rows:
        return "두 조건 모두 SKILL.md를 언급하지 않았습니다."
    return "\n".join([QUOTE_OPEN, "| 문장 | 원문 |", "|---|---|", *rows, QUOTE_CLOSE])


STYLE_NAME = {"HANDA": "한다체", "NOMINAL": "명사형(-음·-기·-함)", "NOUNSTOP": "명사 종결", "FRAGMENT": "개조식",
              "LABEL": "항목 이름", "HAPSYO": "합니다체", "HAEYO": "해요체", "OTHER": "기타"}
FACT_NAME = {"number": "수치", "name": "「」 이름", "latin": "영문 단어"}
LIST_OPEN = "<!-- hangul-disable -- 결과 문서에서 뽑은 단어를 그대로 옮긴다 -->"


def _rows_docs(data: dict) -> list[dict]:
    """대표 후보 문서들(번호순)과 원문 참고 문서."""
    ds = sorted((d for d in data["docs"].values() if d.get("facts")), key=lambda d: (d["side"], d["idx"]))
    return ds + ([data["reference"]] if data.get("reference") else [])


def _doc_name(d: dict) -> str:
    return d["name"] if d["id"] == "ref" else d["id"]


def block_reference(data: dict) -> str:
    ref = data.get("reference")
    if not ref:
        return "원문 참고 문서가 없습니다."
    lines = [f"| 지표 | 일반 AI 평균(범위) | 플러그인 평균(범위) | {ref['name']} |", "|---|---|---|---|"]
    for k, name, _, _, _ in T.METRICS:
        cells = []
        for side in ("off", "on"):
            mean, lo, hi = _side_stats(data, side, k)
            cells.append("-" if mean is None else f"{mean:.2f} ({lo:.2f}~{hi:.2f})")
        lines.append(f"| {name} | {cells[0]} | {cells[1]} | {_fmt(ref['values'].get(k))} |")
    lines += ["", f"양식에 있던 줄을 뺀 서술문과 목록 문장의 끝맺음 분포입니다(문서 한 편의 문장 수, 조건은 평균). 한다체 비율은 한다체 문장 수를 "
                  f"{', '.join(STYLE_NAME[c] for c in ('HANDA', 'NOMINAL', 'NOUNSTOP', 'FRAGMENT'))} 문장 수의 합으로 나눈 값입니다.", "",
              f"| 끝맺음 | 일반 AI | 플러그인 | {ref['name']} |", "|---|---|---|---|"]

    def side_mean(side, f):
        xs = [f(d) for d in data["docs"].values() if d["side"] == side and d["eligible"] and d.get("styles") is not None]
        return sum(xs) / len(xs) if xs else None

    def handa_ratio(st):
        n = sum(st.get(c, 0) for c in ("HANDA", "NOMINAL", "NOUNSTOP", "FRAGMENT"))
        return st.get("HANDA", 0) / n if n else None

    for c in ("HANDA", "NOMINAL", "NOUNSTOP", "FRAGMENT"):
        vals = [side_mean(s, lambda d, c=c: d["styles"].get(c, 0)) for s in ("off", "on")]
        lines.append(f"| {STYLE_NAME[c]} | {_fmt(vals[0], 1)} | {_fmt(vals[1], 1)} | {ref['styles'].get(c, 0)} |")
    vals = [side_mean(s, lambda d: handa_ratio(d["styles"]) or 0.0) for s in ("off", "on")]
    lines.append(f"| 한다체 비율 | {_fmt(vals[0])} | {_fmt(vals[1])} | {_fmt(handa_ratio(ref['styles']))} |")
    return "\n".join(lines)


def block_facts(data: dict) -> str:
    rows = _rows_docs(data)
    if not rows:
        return "사실 확인 결과가 없습니다."
    lines = ["| 문서 | [확인 필요] | 입력에 없는 수치 | 입력에 없는 「」 이름 | 입력에 없는 영문 단어 | 그중 같은 줄에 [확인 필요]가 없는 수 |",
             "|---|---|---|---|---|---|"]
    for d in rows:
        f = d["facts"]
        lines.append(f"| {_doc_name(d)} | {f['confirm']} | {f['counts']['number']} | {f['counts']['name']} | "
                     f"{f['counts']['latin']} | {f['unmarked']} |")
    lines += ["", "입력에 없는 수치와 「」 이름이 나온 줄을 모두 옮겼습니다. 표시 열은 같은 줄에 [확인 필요]가 있으면 '있음'입니다.", "",
              QUOTE_OPEN, "| 문서 | 요구사항 | 줄 | 뽑은 말 | 표시 | 결과 문서의 줄 |", "|---|---|---|---|---|---|"]
    for d in rows:
        lines_of = d["src"].splitlines()
        for x in d["facts"]["items"]:
            if x["kind"] == "latin":
                continue
            line = MARKER.sub("", lines_of[x["line"] - 1])
            lines.append(f"| {_doc_name(d)} | {x['sec'] or '-'} | {x['line']} | {_cell(x['text'])} | "
                         f"{'있음' if x['marked'] else '없음'} | {_cell(line)} |")
    lines += [QUOTE_CLOSE, "", "입력에 없는 영문 단어(괄호 안은 나온 횟수):", "", LIST_OPEN, "| 문서 | 단어 |", "|---|---|"]
    for d in rows:
        cnt = Counter(x["text"] for x in d["facts"]["items"] if x["kind"] == "latin")
        lines.append(f"| {_doc_name(d)} | {_cell(', '.join(f'{w}({n})' for w, n in sorted(cnt.items())) or '-')} |")
    lines.append(QUOTE_CLOSE)
    return "\n".join(lines)


def block_form(data: dict) -> str:
    rows = _rows_docs(data)
    if not rows:
        return "양식 확인 결과가 없습니다."
    lines = ["| 문서 | 고유번호·명칭 제목 | 순서 | 양식 고정 줄 | 항목이 빠지거나 순서가 다른 요구사항 | 채운 칸 | [확인 필요]만 쓴 칸 | 해당 없음 | 빈 칸 | 양식에 없는 고유번호 |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for d in rows:
        f = d["form_fit"]
        fl = f["fields"]
        lines.append(f"| {_doc_name(d)} | {f['kept']}/{f['total']} | {'같음' if f['order_ok'] else '다름'} | "
                     f"{f['fixed_kept']}/{f['fixed_total']} | {', '.join(f['field_problems']) or '-'} | {fl['filled']} | "
                     f"{fl['confirm']} | {fl['none']} | {fl['empty']} | {', '.join(f['extra_ids']) or '-'} |")
    return "\n".join(lines)


BLOCKS = {"settings": block_settings, "runs": block_runs, "metrics": block_metrics, "cards": block_cards,
          "process": block_process, "judge": block_judge, "exposure": block_exposure, "mentions": block_mentions,
          "reference": block_reference, "facts": block_facts, "form": block_form}


def render_record(data: dict, text: str) -> str:
    def sub(m):
        name = m.group(1)
        fn = BLOCKS.get(name)
        if not fn:
            return m.group(0)
        return f"<!-- case-study:begin {name} -->\n{fn(data)}\n<!-- case-study:end {name} -->"

    return BEGIN.sub(sub, text)


SLOT = re.compile(r"<!--slot:([\w-]+)-->")


def page_slots(path: Path) -> dict[str, str]:
    """연구별 페이지 글. '<!--slot:이름-->' 줄 다음부터 다음 표시 줄 앞까지가 그 자리의 글이다(끝 줄바꿈 하나는 뺀다)."""
    if not path.exists():
        return {}
    parts = re.split(r"^<!--slot:([\w-]+)-->\n", path.read_text(encoding="utf-8"), flags=re.M)
    return {name: body[:-1] if body.endswith("\n") else body for name, body in zip(parts[1::2], parts[2::2])}


def render_page(data: dict) -> str | None:
    if not TEMPLATE.exists():
        return None
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    tpl = TEMPLATE.read_text(encoding="utf-8")
    if "/*DATA*/null" not in tpl:
        raise SystemExit("틀에 /*DATA*/null 자리가 없다")
    slots = page_slots(PAGE_TEXT)
    missing = sorted(set(SLOT.findall(tpl)) - set(slots))
    if missing:
        raise SystemExit(f"페이지 글 {PAGE_TEXT}에 없는 자리: {', '.join(missing)}")
    tpl = SLOT.sub(lambda m: slots[m.group(1)], tpl)
    return tpl.replace("/*DATA*/null", payload)


def cmd_render(args) -> int:
    data = json.loads(DATA.read_text(encoding="utf-8"))
    if RECORD.exists():
        RECORD.write_text(render_record(data, RECORD.read_text(encoding="utf-8")), encoding="utf-8")
        print(f"→ {RECORD}")
    page = render_page(data)
    if page is None:
        print(f"페이지 틀이 없어 건너뛴다: {TEMPLATE}")
    else:
        PAGE.write_text(page, encoding="utf-8")
        print(f"→ {PAGE} ({len(page.encode()) // 1024}KB)")
    return 0


# ── verify ────────────────────────────────────────────────────────


def _collapse(s: str) -> str:
    return " ".join(s.split())


def verify_data(data: dict, run_check: bool = True) -> list[str]:
    errs = []
    docs = data["docs"]
    for did, d in docs.items():
        f = DOCS / f"{did}.md"
        if not f.exists():
            errs.append(f"{did}: 원문 파일 없음")
            continue
        raw = f.read_text(encoding="utf-8")
        if sha1(raw) != d["sha1"] or unicodedata.normalize("NFC", raw) != d["src"]:
            errs.append(f"{did}: 원문 해시가 다르다")
        if run_check:
            out = R.RUNS / d["run"] / d["arm"] / TASK_ID / str(d["idx"]) / "out"
            prim = next(out.rglob(OUT_NAME), None) if out.exists() else None
            if prim is None or sha1(prim.read_text(encoding="utf-8")) != d["sha1"]:
                errs.append(f"{did}: 실행 결과 문서와 해시가 다르다")
        n = len(d["src"])
        for s in d["sentences"]:
            if not (0 <= s["start"] < s["end"] <= n):
                errs.append(f"{s['id']}: 범위 밖")
        for m in d["marks"]:
            if not (0 <= m["start"] <= m["end"] <= n):
                errs.append(f"{did} 표시 범위 밖: {m}")
        dc = d.get("draft_changes")
        if dc:
            for e in dc["edits"]:
                if e["old"] not in d["draft"] or e["new"] not in d["src"]:
                    errs.append(f"{did}: 초안·최종 인용이 원문에 없다")
                if "".join(t for k, t in e["segs"] if k != "ins") != e["old"] or \
                        "".join(t for k, t in e["segs"] if k != "del") != e["new"]:
                    errs.append(f"{did}: 낱말 차이 조각이 원문과 맞지 않는다")
    ids = {s["id"] for d in docs.values() for s in d["sentences"]}
    for c in data["comparisons"]:
        ns = {p["n"]: p for p in c["pairs"]}
        for p in c["pairs"]:
            if p["a"] not in ids or p["b"] not in ids:
                errs.append(f"쌍 p{p['n']}: 없는 문장 id")
            if not (p["a"].startswith(c["off"] + ":") and p["b"].startswith(c["on"] + ":")):
                errs.append(f"쌍 p{p['n']}: 문서가 맞지 않는다")
        for p in c["pairs"]:
            for cat, (ea, eb) in p["ev"].items():
                for did, idxs in ((c["off"], ea), (c["on"], eb)):
                    if any(docs[did]["marks"][i].get("cat") != cat for i in idxs):
                        errs.append(f"쌍 p{p['n']}: {cat} 근거 표시의 범주가 다르다")
        for cat, cd in c["cards"].items():
            for n in cd["forward"] + cd["reverse"]:
                if n not in ns or cat not in ns[n]["ev"]:
                    errs.append(f"{cat}: 근거 없는 쌍 p{n}")
                    continue
                a, b = ns[n]["ev"][cat]
                if n in cd["forward"] and not len(a) > len(b) or n in cd["reverse"] and not len(b) > len(a):
                    errs.append(f"{cat}: 방향이 근거와 맞지 않는 쌍 p{n}")
                if ns[n]["equiv"] == "different":
                    errs.append(f"{cat}: 다른 내용 쌍 p{n}을 보였다")
    again = select_featured(docs, data["meta"]["preregistration"]["vector"])
    if again != data["featured"]:
        errs.append(f"대표 선택을 다시 계산하면 다르다: {again} ≠ {data['featured']}")
    prereg = data["meta"]["preregistration"]
    overrides = json.loads(OVERRIDES.read_text(encoding="utf-8")) if OVERRIDES.exists() else {}
    for did, d in docs.items():
        if "facts" not in d:  # 양식 연구만 다시 잰다
            continue
        doc = Document.from_text(d["src"])
        blocks = doc_blocks(doc, prereg["sections"], overrides.get(did, {}))
        sents = doc_sentences(doc, did, blocks)
        if _plain(blocks) != d["blocks"] or _plain(sents) != d["sentences"]:
            errs.append(f"{did}: 절이나 문장을 다시 나누면 다르다")
        again = _plain(checks(d["src"], sents, blocks, prereg))
        for k in ("styles", "facts", "form_fit"):
            if again.get(k) != d.get(k):
                errs.append(f"{did}: {k}을 다시 계산하면 다르다")
        for x in d["facts"]["items"]:
            if d["src"][x["start"] : x["end"]] != x["text"]:
                errs.append(f"{did}: 사실 확인 낱말 위치가 원문과 맞지 않는다: {x['text']}")
    if data.get("reference") and _plain(build_reference(prereg)) != data["reference"]:
        errs.append(f"원문 참고 문서 {data['reference']['path']}를 다시 재면 다르다")
    return errs


def _plain(x):
    """JSON으로 한 번 옮긴 값(튜플은 리스트가 된다). data.json에서 읽은 값과 견줄 때 쓴다."""
    return json.loads(json.dumps(x, ensure_ascii=False))


def transcription_chunks(line: str) -> list[str]:
    """옮겨 적은 글줄에서 원본 PDF 글자와 맞춰 볼 조각. 옮긴 사람이 덧붙인 줄(첫 제목, 출처, 생략 표시)과 표 구분 줄은 뺀다."""
    s = line.strip()
    if not s or s.startswith(("# ", "> 출처")) or re.fullmatch(r"\|?(-+\|)+-*", s.replace(" ", "")) \
            or re.fullmatch(r"(-\s*)?\[생략:.*\]", s):
        return []
    if s.startswith("|"):
        return [c.strip() for c in s.strip("|").split("|") if c.strip()]
    s = re.sub(r"^(#+|-|※)\s*", "", s)
    if m := re.match(r"([A-Z]{3}-\d{3}) (.+)", s):
        return [m.group(1), m.group(2)]
    for f in FIELDS:
        if s == f or s.startswith(f + ":"):
            rest = s[len(f) + 1 :].strip()
            return [f] + ([rest] if rest else [])
    return [s]


def verify_transcription(task: dict) -> list[str]:
    """작업 폴더 입력과 원문 참고 문서의 모든 글줄이 원본 PDF 글자에 있는지 본다(공백 무시). 원본 PDF 해시도 본다."""
    src = task.get("source") or {}
    files = src.get("files") or {}
    if not files:
        return []
    errs = []
    pdf = R.ROOT / files["pdf"]
    if hashlib.sha256(pdf.read_bytes()).hexdigest() != src["sha256"]:
        errs.append(f"원본 PDF 해시가 기록과 다르다: {files['pdf']}")
    raw = (R.ROOT / files["text"]).read_text(encoding="utf-8")
    flat = _squash(re.sub(r"-\s*\d+\s*-", "", re.sub(r"\[\[page \d+\]\]", "", raw)))
    ws = R.ROOT / (task.get("snapshot") or {}).get("root", ".")
    paths = [ws / x for x in (task.get("study") or {}).get("inputs", [])] + [R.ROOT / files["reference"]]
    for path in paths:
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for c in transcription_chunks(line):
                if _squash(c) not in flat:
                    errs.append(f"{path.relative_to(R.ROOT)}:{i}: 원본 PDF 글자에 없다: {c[:60]}")
    return errs


def verify_record(data: dict, text: str) -> list[str]:
    errs = []
    if render_record(data, text) != text:
        errs.append("case-study.md의 생성 구간이 data.json과 다르다(render를 다시 돌린다)")
    srcs = [_collapse(d["src"]) for d in data["docs"].values()]
    if data.get("reference"):
        srcs.append(_collapse(data["reference"]["src"]))
    drafts = [_collapse(d["draft"]) for d in data["docs"].values() if d.get("draft")]
    for block in re.findall(re.escape(QUOTE_OPEN) + r"\n(.*?)\n" + re.escape(QUOTE_CLOSE), text, re.DOTALL):
        for row in block.splitlines()[2:]:
            cells = [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", row)[1:-1]]
            for cell in cells:
                if len(cell) < 8 or cell.startswith(("p", "일반 AI:", "플러그인:")) and len(cell) < 12:
                    continue
                if cell in ("일반 AI가 나쁨", "플러그인이 나쁨") or re.fullmatch(r"(off|on)-\d+:\d+", cell):
                    continue
                if cell.startswith(("일반 AI:", "플러그인:")):
                    for frag in re.findall(r"'([^']+)'", cell):
                        if not any(frag in s for s in srcs):
                            errs.append(f"근거 인용이 원문에 없다: {frag[:40]}")
                    continue
                if not any(cell in s for s in srcs + drafts):
                    errs.append(f"인용이 원문에 없다: {cell[:60]}")
    return errs


def cmd_verify(args) -> int:
    data = json.loads(DATA.read_text(encoding="utf-8"))
    errs = verify_data(data, run_check=not args.no_runs) + verify_transcription(task_def())
    if RECORD.exists():
        errs += verify_record(data, RECORD.read_text(encoding="utf-8"))
    page = render_page(data)
    if page is not None and (not PAGE.exists() or PAGE.read_text(encoding="utf-8") != page):
        errs.append("page.html이 data.json과 틀로 다시 만든 것과 다르다(render를 다시 돌린다)")
    if PAGE.exists():
        m = re.search(r'<script id="data" type="application/json">(.*?)</script>', PAGE.read_text(encoding="utf-8"),
                      re.DOTALL)
        if m and json.loads(m.group(1).replace("<\\/", "</")) != data:
            errs.append("page.html에 넣은 데이터가 data.json과 다르다")
    for e in errs:
        print("실패:", e)
    n_quotes = sum(len(c["pairs"]) for c in data["comparisons"])
    print(f"문서 {len(data['docs'])}개 · 비교 {len(data['comparisons'])}개 · 쌍 {n_quotes}개 → "
          + ("통과" if not errs else f"실패 {len(errs)}건"))
    return 0 if not errs else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="사례 연구 대조")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("build")
    p.add_argument("run_dirs", nargs="+")
    p.add_argument("--model", default="sonnet")
    p.add_argument("--effort", default="medium")
    p.add_argument("--budget", type=float, default=1.0)
    p.add_argument("--claude", default=R.which("claude") or "claude")
    p.add_argument("--no-llm", action="store_true", help="문장 짝 동등성을 묻지 않는다(시험용)")
    p.set_defaults(func=cmd_build)
    p = sub.add_parser("render")
    p.set_defaults(func=cmd_render)
    p = sub.add_parser("verify")
    p.add_argument("--no-runs", action="store_true", help="실행 폴더 없이 확인한다")
    p.set_defaults(func=cmd_verify)
    for sp in sub.choices.values():
        sp.add_argument("--tasks-file", default=str(DEFAULT_TASKS.relative_to(R.ROOT)),
                        help="사례 연구 과제 파일(기본: 2차 사례 연구)")
    args = ap.parse_args(argv)
    configure(args.tasks_file)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
